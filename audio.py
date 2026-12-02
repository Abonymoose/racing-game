"""Procedural audio. Everything is synthesized; no sound files.

The engine is a small physical model streamed in real time (numpy):
  combustion pulses at the firing frequency of an inline-6 (uneven per cylinder,
  noisy, with misfires/pops off-throttle and a fuel-cut rev limiter)
  -> exhaust pipe comb filters + fixed body/exhaust resonances (formants stay put
     in Hz while the pitch moves, which is what makes it read as a real engine)
  -> muffler low-pass, intake noise, load-dependent saturation.
Bots get their own (4-cylinder) voices, panned and attenuated by distance.
Tyre squeal, road rumble and wind are streamed in the same mix.
Menu music (music.py) is rendered once on a background thread and looped on its own
channel, with its own volume.

If numpy or an audio device is missing, everything becomes a silent no-op.
"""
import math
import threading

import pygame

try:
    import numpy as np
except ImportError:          # pragma: no cover
    np = None

from config import clamp
from music import build_music

SAMPLE_RATE = 44100
CHUNK = 2048                 # ~46 ms per queued block
SUB = 512                    # synthesis granularity (rendered a bit per frame)
STREAM_CH = 0
MUSIC_CH = 1
MUSIC_FADE_IN = 0.8           # seconds
MUSIC_FADE_OUT = 0.35
MAX_BOT_VOICES = 2


# ---------------------------------------------------------------- DSP helpers
_pow_cache = {}


def iir1(x, p, y0):
    """y[n] = x[n] + p*y[n-1] (p real or complex, |p| < 1), vectorised in blocks."""
    n = len(x)
    out = np.empty(n, dtype=complex if isinstance(p, complex) else float)
    B = 256
    for s in range(0, n, B):
        xb = x[s:s + B]
        m = len(xb)
        key = (p, m)
        pk = _pow_cache.get(key)
        if pk is None:
            pk = _pow_cache[key] = p ** np.arange(m)
        y = pk * (p * y0 + np.cumsum(xb / pk))
        out[s:s + m] = y
        y0 = y[-1]
    return out, y0


class OnePole:
    """One-pole low-pass with state (cutoff in Hz)."""

    def __init__(self, fc, sr):
        self.a = math.exp(-2 * math.pi * fc / sr)
        self.y = 0.0

    def __call__(self, x):
        y, self.y = iir1((1 - self.a) * x, self.a, self.y)
        return y


class Resonator:
    """Two-pole resonant band-pass (complex one-pole), fixed centre frequency."""

    def __init__(self, f, bw, sr):
        r = math.exp(-math.pi * bw / sr)
        self.p = complex(r * math.cos(2 * math.pi * f / sr), r * math.sin(2 * math.pi * f / sr))
        self.g = (1 - r) * 2
        self.y = 0j

    def __call__(self, x):
        y, self.y = iir1(x.astype(complex) * self.g, self.p, self.y)
        return y.imag


class Comb:
    """Feedback comb y[n] = x[n] + g*y[n-D] (exhaust pipe standing waves)."""

    def __init__(self, delay_s, g, sr):
        self.D = max(2, int(delay_s * sr))
        self.g = g
        self.hist = np.zeros(self.D)

    def __call__(self, x):
        D, n = self.D, len(x)
        full = np.concatenate([self.hist, np.zeros(n)])
        for s in range(0, n, D):
            m = min(D, n - s)
            full[D + s:D + s + m] = x[s:s + m] + self.g * full[s:s + m]
        self.hist = full[-D:].copy()
        return full[D:]


# ---------------------------------------------------------------- engine voice
class EngineVoice:
    """One engine. Two layers, mixed:

    tone   - the engine note: sine partials at crank orders (multiples of half the crank
             speed, as a 4-stroke repeats every two revolutions), louder high orders under
             load. This is what reads as a clear, pitched engine.
    pulses - combustion pulses at the firing frequency through exhaust combs and fixed
             body resonances (formants stay put in Hz while the pitch moves), muffled.
             This adds the rasp and texture; noise is kept to a minimum.
    """

    def __init__(self, sr, kind, seed, lite=False):
        d = ENGINE_SOUNDS[kind]
        self.sr = sr
        self.kind = kind
        self.lite = lite            # bots: the note only (they're further away and quieter)
        self.ncyl = d["cyl"]
        self.rng = np.random.default_rng(seed)
        self.phase = 0.0
        self.crank = 0.0
        self.rpm = 900.0
        self.load = 0.0
        self.gain = 0.0
        self.tau = d["tau"]
        self.orders = d["orders"]
        self.order_ph = self.rng.uniform(0, 2 * math.pi, len(self.orders))
        self.tone_w = d["tone"]
        self.cyl_amp = 1 + self.rng.uniform(-d["uneven"], d["uneven"], self.ncyl)
        self.jit = self.rng.uniform(-1, 1, 997)
        self.miss = self.rng.uniform(0, 1, 997)
        self.pop = self.rng.uniform(0, 1, 991)
        self.res = [(Resonator(f, bw, sr), g, lg) for f, bw, g, lg in d["formants"]]
        self.combs = [(Comb(dl, g, sr), w) for dl, g, w in d["combs"]]
        self.noise_lp = OnePole(900, sr)
        self.muffler = OnePole(2200, sr)
        self.muffler2 = OnePole(2600, sr)
        self.dc = OnePole(25, sr)
        self.intake_lp = OnePole(650, sr)
        self.wobble = OnePole(6, sr)          # slow cycle-to-cycle life in the note
        f0, bw0 = d["formants"][0][:2]
        self.tone_res = Resonator(f0, bw0 * 1.5, sr)
        self.pitch = d.get("pitch", 1.0)
        self.turbo = d.get("turbo", False) and not lite
        self.boost = 0.0
        self.whistle_ph = 0.0
        self.bov = 0.0                         # blow-off: seconds left of the "pssh"
        self.bov_lp = Resonator(2200, 1800, sr)

    def _pulse(self, t):
        u = t / self.tau
        return u * np.exp(1 - u)

    def render(self, n, rpm, load, gain, limiter=False, lift=9.0):
        sr = self.sr
        load_before = self.load
        rpm = rpm * self.pitch
        r = np.linspace(self.rpm, rpm, n, endpoint=False)
        ld = np.linspace(self.load, load, n, endpoint=False)
        gn = np.linspace(self.gain, gain, n, endpoint=False)
        self.rpm, self.load, self.gain = rpm, load, gain
        rr = r / 7500.0

        # ---- combustion pulses (texture)
        f = r / 60.0 * self.ncyl / 2.0                       # firing frequency
        ph = self.phase + np.cumsum(f / sr)
        self.phase = ph[-1] % (self.ncyl * 997 * 991)
        k = np.floor(ph).astype(np.int64)
        tsince = (ph - k) / f                                 # seconds since last firing

        def firing_amp(kk):
            a = self.cyl_amp[kk % self.ncyl] * (1 + 0.06 * self.jit[kk % 997])
            # off-throttle: lean misfires give the burble
            a = np.where(self.miss[kk % 997] < 0.15 * (1 - ld), a * 0.3, a)
            if limiter:
                a = np.where((kk // self.ncyl) % 3 == 0, 0.0, a)
            return a * (0.45 + 0.55 * ld)

        if self.lite:
            pulses = 0.0
        else:
            noise = self.rng.standard_normal(n)
            nlp = self.noise_lp(noise)
            x = (firing_amp(k) * self._pulse(tsince)
                 + firing_amp(k - 1) * self._pulse(tsince + 1 / f)) * (1 + 0.12 * nlp)
            if lift < 1.4 and rpm > 3200:                     # pops on the overrun
                pop_mask = (self.pop[k % 991] < 0.05) & (ld < 0.3)
                x += pop_mask * self.noise_lp(noise) * np.exp(-tsince / 0.006) * 4.0
            ex = sum(c(x) * w for c, w in self.combs)
            body = sum(res(x) * (g + lg * ld) for res, g, lg in self.res)
            pulses = self.muffler2(self.muffler(0.5 * ex + body))
            pulses += self.intake_lp(noise) * ld * rr * rr * 0.12   # a breath of intake, no hiss

        # ---- the note: crank-order partials
        crank = self.crank + np.cumsum(r / 60.0 / sr)
        self.crank = crank[-1] % 2.0                          # orders are multiples of 0.5
        life = 1.0 if self.lite else 1 + 2.4 * self.wobble(noise)
        tone = np.zeros(n)
        fire = self.ncyl / 2.0
        for (order, amp), p0 in zip(self.orders, self.order_ph):
            hz = order * rpm / 60.0
            if hz > 6000:
                continue
            if order > fire:                                  # upper orders open up with load
                a = amp * (0.35 + 0.65 * ld)
            elif order < fire:                                # sub-orders burble off throttle
                a = amp * (0.75 + 0.25 * (1 - ld))
            else:
                a = amp * (0.6 + 0.4 * ld)
            tone += a * np.sin(2 * np.pi * order * crank + p0)
        tone *= life * (0.55 + 0.45 * ld)
        if limiter:
            tone *= np.where((k // self.ncyl) % 3 == 0, 0.3, 1.0)
        if self.lite:
            out = tone * 1.3
        else:
            tone = self.tone_res(tone) * 0.5 + tone             # sits in the low body resonance
            out = self.tone_w * tone + (1 - self.tone_w) * pulses * 2.2
            out -= self.dc(out)
        # gentle saturation: rounder under load, never a square buzz
        out = np.tanh(out * (0.9 + 0.5 * ld)) * (0.85 + 0.35 * rr) * 0.55
        if self.turbo:
            out += self._turbo(n, rpm / self.pitch, load, load_before, ld)
        return out * gn

    def _turbo(self, n, rpm, load, load_before, ld):
        """The turbo's whistle as it spools, and the blow-off valve when you lift."""
        sr = self.sr
        want = clamp((rpm - 2800.0) / 2600.0, 0.0, 1.0) * load
        b0 = self.boost
        self.boost += (want - b0) * min(1.0, n / sr * (1.5 if want > b0 else 6.0))
        bb = np.linspace(b0, self.boost, n, endpoint=False)
        fw = 2400 + 3600 * bb
        ph = self.whistle_ph + np.cumsum(2 * np.pi * fw / sr)
        self.whistle_ph = ph[-1] % (2 * np.pi)
        extra = np.sin(ph) * bb * bb * 0.035 * (0.4 + 0.6 * ld)
        if load_before > 0.6 and load < 0.3 and b0 > 0.45:
            self.bov = 0.32
        if self.bov > 0:
            t = np.arange(n) / sr
            env = np.exp(-(0.32 - self.bov + t) / 0.09)
            extra += self.bov_lp(self.rng.standard_normal(n)) * env * 0.5
            self.bov = max(0.0, self.bov - n / sr)
        return extra


# crank orders (multiple of crank speed, relative amplitude); firing order = cylinders / 2
ENGINE_SOUNDS = {
    "I4": dict(cyl=4, tau=0.0007, uneven=0.08, tone=0.55,
               orders=[(2, 1.0), (4, 0.42), (1, 0.16), (6, 0.22), (3, 0.10), (8, 0.08)],
               formants=[(150, 70, 0.9, 0.2), (420, 160, 0.55, 0.35), (1000, 380, 0.12, 0.3)],
               combs=[(0.0028, 0.5, 0.7), (0.0043, -0.4, 0.3)]),
    "V6": dict(cyl=6, tau=0.0008, uneven=0.12, tone=0.6,
               orders=[(3, 1.0), (1.5, 0.42), (6, 0.30), (4.5, 0.18), (0.5, 0.08), (9, 0.08)],
               formants=[(95, 45, 1.1, 0.3), (240, 90, 0.7, 0.3), (620, 220, 0.22, 0.5)],
               combs=[(0.0036, 0.55, 0.6), (0.0055, -0.45, 0.4)]),
    "V8": dict(cyl=8, tau=0.0010, uneven=0.26, tone=0.62,
               orders=[(4, 0.85), (2, 0.75), (1, 0.42), (0.5, 0.30), (3, 0.22), (8, 0.18), (6, 0.10)],
               formants=[(72, 35, 1.2, 0.3), (180, 70, 0.8, 0.3), (470, 170, 0.22, 0.5)],
               combs=[(0.0046, 0.55, 0.6), (0.0069, -0.45, 0.4)]),
    # a boxer: an uneven, offbeat burble under the six's note
    "FLAT 6": dict(cyl=6, tau=0.0009, uneven=0.3, tone=0.58,
                   orders=[(3, 0.9), (1.5, 0.62), (0.5, 0.26), (6, 0.2), (4.5, 0.16), (1, 0.12)],
                   formants=[(85, 40, 1.15, 0.3), (210, 80, 0.75, 0.3), (540, 200, 0.2, 0.5)],
                   combs=[(0.0040, 0.55, 0.6), (0.0062, -0.45, 0.4)]),
    # two rotors: even, buzzy, pitched up
    "ROTARY": dict(cyl=4, tau=0.0005, uneven=0.03, tone=0.45, pitch=1.18,
                   orders=[(2, 1.0), (4, 0.62), (6, 0.45), (8, 0.3), (1, 0.08), (10, 0.12)],
                   formants=[(260, 120, 0.8, 0.3), (850, 300, 0.5, 0.4), (1800, 600, 0.15, 0.3)],
                   combs=[(0.0022, 0.6, 0.7), (0.0035, -0.4, 0.3)]),
    "TURBO I4": dict(cyl=4, tau=0.0008, uneven=0.07, tone=0.55, turbo=True,
                     orders=[(2, 1.0), (4, 0.36), (1, 0.18), (6, 0.16), (3, 0.08)],
                     formants=[(140, 65, 0.95, 0.2), (390, 150, 0.5, 0.3), (950, 360, 0.1, 0.25)],
                     combs=[(0.0030, 0.5, 0.7), (0.0046, -0.4, 0.3)]),
    # ten and twelve: high, smooth, screaming
    "V10": dict(cyl=10, tau=0.0007, uneven=0.1, tone=0.65, pitch=1.08,
                orders=[(5, 1.0), (2.5, 0.45), (10, 0.3), (7.5, 0.15), (1, 0.06)],
                formants=[(130, 60, 1.0, 0.3), (380, 150, 0.6, 0.4), (950, 350, 0.18, 0.5)],
                combs=[(0.0032, 0.55, 0.6), (0.0050, -0.45, 0.4)]),
    "V12": dict(cyl=12, tau=0.0006, uneven=0.05, tone=0.75, pitch=1.05,
                orders=[(6, 1.0), (3, 0.42), (12, 0.25), (9, 0.1), (1.5, 0.05)],
                formants=[(110, 50, 1.0, 0.3), (330, 130, 0.6, 0.4), (820, 300, 0.18, 0.5)],
                combs=[(0.0030, 0.55, 0.6), (0.0047, -0.45, 0.4)]),
}


class ElectricVoice:
    """An electric motor: a clean whine that climbs with speed, a gear whine above it, and a
    soft hum at a standstill. No combustion, no gear changes."""

    def __init__(self, sr, seed, lite=False):
        self.sr = sr
        self.lite = lite
        self.rpm = 900.0
        self.load = 0.0
        self.gain = 0.0
        self.ph = np.zeros(4)
        self.rng = np.random.default_rng(seed)

    def render(self, n, rpm, load, gain, limiter=False, lift=9.0):
        sr = self.sr
        r = np.linspace(self.rpm, rpm, n, endpoint=False)
        ld = np.linspace(self.load, load, n, endpoint=False)
        gn = np.linspace(self.gain, gain, n, endpoint=False)
        self.rpm, self.load, self.gain = rpm, load, gain
        f1 = 60 + r * 0.118                   # motor: ~160 Hz idling, ~980 Hz flat out
        out = np.zeros(n)
        for i, (mult, amp) in enumerate(((1.0, 1.0), (2.0, 0.32), (3.27, 0.16), (0.5, 0.22))):
            ph = self.ph[i] + np.cumsum(2 * np.pi * f1 * mult / sr)
            self.ph[i] = ph[-1] % (2 * np.pi)
            out += amp * np.sin(ph)
        rr = np.clip(r / 7000.0, 0, 1)
        out *= (0.22 + 0.78 * ld) * (0.35 + 0.65 * rr) * 0.58
        return out * gn



def engine_voice(sr, kind="V6", seed=11, lite=False):
    if kind == "ELECTRIC":
        return ElectricVoice(sr, seed, lite)
    return EngineVoice(sr, kind if kind in ENGINE_SOUNDS else "V6", seed, lite)


class Squeal:
    """Tyre squeal: wobbly tone + band-passed hiss; surface sets tone/noise balance."""

    def __init__(self, sr):
        self.sr = sr
        self.rng = np.random.default_rng(5)
        self.phase = 0.0
        self.amp = 0.0
        self.fm = OnePole(8, sr)
        self.hiss = Resonator(2300, 1400, sr)
        self.gravel = OnePole(900, sr)

    def render(self, n, amount, tonal):
        sr = self.sr
        a = np.linspace(self.amp, amount, n, endpoint=False)
        self.amp = amount
        if amount < 1e-3 and a[0] < 1e-3:
            return np.zeros(n)
        noise = self.rng.standard_normal(n)
        wobble = self.fm(noise) * 2500
        f = 980 + 120 * amount + wobble
        ph = self.phase + np.cumsum(2 * math.pi * f / sr)
        self.phase = ph[-1] % (2 * math.pi)
        tone = np.sin(ph) + 0.35 * np.sin(2 * ph + 0.5) + 0.15 * np.sin(3 * ph)
        hiss = self.hiss(noise) * 3
        grit = self.gravel(noise) * (self.rng.uniform(0, 1, n) < 0.3) * 3
        return a * (tonal * (0.5 * tone + 0.3 * hiss) + (1 - tonal) * (0.4 * hiss + grit))


class Ambience:
    """Road rumble + wind, both scale with speed."""

    def __init__(self, sr):
        self.rng = np.random.default_rng(9)
        self.road = OnePole(220, sr)
        self.road2 = OnePole(220, sr)
        self.wind_lp = OnePole(1600, sr)
        self.wind_hp = OnePole(300, sr)
        self.lvl = (0.0, 0.0)

    def render(self, n, road, wind):
        r = np.linspace(self.lvl[0], road, n, endpoint=False)
        w = np.linspace(self.lvl[1], wind, n, endpoint=False)
        self.lvl = (road, wind)
        noise = self.rng.standard_normal(n)
        rumble = self.road2(self.road(noise)) * 6
        wl = self.wind_lp(noise)
        windn = (wl - self.wind_hp(wl)) * 1.5
        return r * rumble + w * windn


# ---------------------------------------------------------------- mixer / public API
class Audio:
    def __init__(self):
        self.ok = False
        self.master = 0.7            # SFX: engines, tyres, effects
        self.music_level = 0.5
        self.music_gain = 0.0
        self.music_data = []         # int16 bytes per loop, from the builder thread
        self.music_snd = None
        self.music_sounds = []
        self.music_track = 0
        self.music_switch = False
        self.music_state = "off"     # off / playing / paused
        self.stream_on = False
        self.state = None
        if np is None:
            return
        try:
            init = pygame.mixer.get_init()
            if not init:
                pygame.mixer.init(SAMPLE_RATE, -16, 2, 512)
                init = pygame.mixer.get_init()
            if not init:
                return
        except pygame.error:
            return
        self.sr, fmt, self.nch = init
        if fmt != -16:
            return
        pygame.mixer.set_num_channels(32)
        pygame.mixer.set_reserved(2)
        self.stream_ch = pygame.mixer.Channel(STREAM_CH)
        self.music_ch = pygame.mixer.Channel(MUSIC_CH)
        # the music loop takes ~0.4 s of numpy work: do it alongside the track builds
        threading.Thread(target=self._build_music, daemon=True).start()
        self.rng = np.random.default_rng(3)
        self._new_voices()
        self.fx = {
            "red": self._beep(587, 0.30),
            "green": self._beep(1175, 0.75),
            "move": self._click(1500, 0.025),
            "select": self._beep_seq([(784, 0.05), (1175, 0.08)]),
            "back": self._click(600, 0.05),
            "lap": self._beep_seq([(988, 0.09), (1319, 0.16)]),
            "record": self._beep_seq([(784, 0.08), (988, 0.08), (1319, 0.22)]),
            "finish": self._beep_seq([(523, 0.12), (659, 0.12), (784, 0.12), (1047, 0.5)]),
            "thud": self._thud(),
            "scrape": self._scrape(),
            "crash": self._crash(),
            "horn": self._horn(415, 523, 0.42),
            "horn_big": self._horn(185, 233, 0.85),
            "whoosh": self._whoosh(),
        }
        self.ok = True

    def _new_voices(self, engines=("V6",)):
        if isinstance(engines, str):
            engines = (engines,)
        self.players = [engine_voice(self.sr, e, 11 + 4 * i) for i, e in enumerate(engines)]
        self.player = self.players[0]
        # per bot slot, one voice per engine type (made when first needed)
        self.bots = [{} for _ in range(MAX_BOT_VOICES)]
        self.squeal = Squeal(self.sr)
        self.amb = Ambience(self.sr)

    # ------------------------------------------------------------ one-shot effects
    def _to_sound(self, mono, pan=0.0):
        mono = np.clip(mono, -1, 1)
        if self.nch == 2:
            l = mono * min(1.0, 1 - pan)
            r = mono * min(1.0, 1 + pan)
            data = np.column_stack([l, r]).ravel()
        else:
            data = mono
        return pygame.mixer.Sound(buffer=(data * 30000).astype(np.int16).tobytes())

    def _env(self, n, attack=0.004, release=0.03):
        i = np.arange(n)
        return np.minimum(1, i / (attack * self.sr)) * np.minimum(1, (n - i) / (release * self.sr))

    def _beep(self, f, dur):
        n = int(self.sr * dur)
        t = np.arange(n) / self.sr
        s = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t)
        return self._to_sound(0.35 * s * self._env(n, release=0.06))

    def _beep_seq(self, notes):
        parts = []
        for f, dur in notes:
            n = int(self.sr * dur)
            t = np.arange(n) / self.sr
            s = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)
            parts.append(0.32 * s * self._env(n))
        return self._to_sound(np.concatenate(parts))

    def _click(self, f, dur):
        n = int(self.sr * dur)
        t = np.arange(n) / self.sr
        return self._to_sound(0.3 * np.sin(2 * np.pi * f * t) * np.exp(-t * 90))

    def _thud(self):
        n = int(self.sr * 0.35)
        t = np.arange(n) / self.sr
        noise = self.rng.standard_normal(n)
        crunch = Resonator(900, 1200, self.sr)(noise) * np.exp(-t * 30) * 1.5
        thump = np.sin(2 * np.pi * (70 - 30 * t) * t) * np.exp(-t * 14)
        rattle = Resonator(2600, 1500, self.sr)(noise) * np.exp(-t * 55) * (np.sin(t * 900) > 0)
        return self._to_sound(np.tanh(0.9 * thump + crunch + 0.6 * rattle) * 0.8)

    def _scrape(self):
        n = int(self.sr * 0.25)
        t = np.arange(n) / self.sr
        noise = self.rng.standard_normal(n)
        s = Resonator(1700, 900, self.sr)(noise) * 2 * np.exp(-t * 10)
        return self._to_sound(np.tanh(s) * 0.6 * self._env(n, release=0.08))

    def _crash(self):
        """A proper smash: a deep thump, crunching metal and glass going everywhere."""
        n = int(self.sr * 1.1)
        t = np.arange(n) / self.sr
        noise = self.rng.standard_normal(n)
        thump = np.sin(2 * np.pi * (58 - 25 * t) * t) * np.exp(-t * 7)
        crunch = Resonator(700, 900, self.sr)(noise) * np.exp(-t * 9) * 1.8
        metal = Resonator(1900, 500, self.sr)(noise) * np.exp(-t * 6) * (0.6 + 0.4 * np.sin(t * 170))
        glass = np.zeros(n)
        for _ in range(26):                      # little bright tinkles scattered after the hit
            k0 = int(self.sr * self.rng.uniform(0.05, 0.8))
            ln = int(self.sr * 0.06)
            f = self.rng.uniform(3500, 7500)
            tt = np.arange(min(ln, n - k0)) / self.sr
            glass[k0:k0 + len(tt)] += np.sin(2 * np.pi * f * tt) * np.exp(-tt * 70) * self.rng.uniform(0.1, 0.3)
        return self._to_sound(np.tanh(1.1 * thump + crunch + 0.5 * metal + glass) * 0.85)

    def _horn(self, f1, f2, dur):
        """Two notes a third apart, a little rough, like a real horn."""
        n = int(self.sr * dur)
        t = np.arange(n) / self.sr
        s = (np.sin(2 * np.pi * f1 * t) + 0.5 * np.sin(4 * np.pi * f1 * t) + np.sin(2 * np.pi * f2 * t)
             + 0.5 * np.sin(4 * np.pi * f2 * t))
        s = np.tanh(2.2 * s) * (1 + 0.04 * np.sin(2 * np.pi * 31 * t))
        return self._to_sound(0.2 * s * self._env(n, attack=0.012, release=0.06))

    def _whoosh(self):
        """Air rushing past a car you've just flown by."""
        n = int(self.sr * 0.55)
        t = np.arange(n) / self.sr
        noise = self.rng.standard_normal(n)
        body = OnePole(700, self.sr)(noise) * 3.0 + Resonator(420, 300, self.sr)(noise) * 0.8
        env = np.sin(np.pi * t / t[-1]) ** 2.2
        return self._to_sound(np.tanh(body * env) * 0.32)

    def _build_music(self):
        try:
            for variant in (0, 1, 2):
                data = build_music(self.sr, variant=variant)
                if self.nch != 2:
                    data = data.mean(axis=1)
                self.music_data.append((data * 32000).astype(np.int16).tobytes())
        except Exception:            # music is a nicety: never take the game down for it
            pass

    # ------------------------------------------------------------ control
    def set_volume(self, level):
        """SFX volume, 0..10."""
        self.master = clamp(level / 10.0, 0.0, 1.0)

    def set_music_volume(self, level):
        self.music_level = clamp(level / 10.0, 0.0, 1.0) ** 1.2 * 0.9

    def music(self, on, dt, prefer=None):
        """Fade the music towards on/off. Call every frame. prefer: a loop to (re)start on
        (the free-roam radio plays its own)."""
        if not self.ok:
            return
        while self.music_data:               # loops arrive from the builder thread
            self.music_sounds.append(pygame.mixer.Sound(buffer=self.music_data.pop(0)))
        if self.music_snd is None:
            if not self.music_sounds:
                return                       # still rendering
            self.music_snd = self.music_sounds[0]
        target = self.music_level if on else 0.0
        step = dt * max(self.music_level, 0.05) / (MUSIC_FADE_IN if on else MUSIC_FADE_OUT)
        self.music_gain += clamp(target - self.music_gain, -step, step)
        ch = self.music_ch
        if self.music_gain > 0.002:
            if (self.music_state != "playing" and prefer is not None and prefer < len(self.music_sounds)
                    and self.music_track != prefer):
                self.music_track = prefer
                self.music_snd = self.music_sounds[prefer]
                ch.play(self.music_snd, loops=-1)
                self.music_switch = False
            elif self.music_state == "off":
                ch.play(self.music_snd, loops=-1)
            elif self.music_state == "paused":
                if self.music_switch and len(self.music_sounds) > 1:
                    # back from a race: the other loop, from the top
                    self.music_track = (self.music_track + 1) % len(self.music_sounds)
                    self.music_snd = self.music_sounds[self.music_track]
                    ch.play(self.music_snd, loops=-1)
                else:
                    ch.unpause()             # carry on where it left off
                self.music_switch = False
            self.music_state = "playing"
            ch.set_volume(self.music_gain)
        elif self.music_state == "playing":
            ch.pause()
            self.music_state = "paused"

    def play(self, name, vol=1.0):
        if not self.ok:
            return
        s = self.fx[name]
        s.set_volume(clamp(self.master * vol, 0.0, 1.0))
        s.play()

    def engine_start(self, engines="V6"):
        """engines: one engine type, or one per player (split screen)."""
        if not self.ok:
            return
        self.music_switch = True             # next time the menus play, change loops
        self._new_voices(engines)
        self.state = None
        self.acc, self.acc_len = [], 0
        self.stream_on = True

    def engine_stop(self):
        if not self.ok:
            return
        self.stream_on = False
        self.stream_ch.stop()
        self.acc, self.acc_len = [], 0

    def silence(self):
        """Pause: let the stream run dry."""
        self.state = None

    def set_state(self, player, bots, surface):
        """player (or a list, one per human) / bots: dicts with rpm, load, limiter, lift,
        slip, speed, off, dist, pan."""
        self.state = (player if isinstance(player, list) else [player], bots, surface)

    def _render(self, n):
        """Synthesise n samples of the live mix; returns interleaved int16 samples."""
        left = np.zeros(n)
        right = np.zeros(n)
        if self.state is None:
            # paused: decay everything to silence smoothly
            idle = dict(rpm=900, load=0, limiter=False, lift=9, slip=0, speed=0, off=False)
            ps, bots, surface, g = [idle] * len(self.players), [], {"road_noise": 0, "grip": 1}, 0.0
        else:
            ps, bots, surface = self.state
            g = 1.0
        m = self.master

        two = len(ps) > 1
        for i, (voice, p) in enumerate(zip(self.players, ps)):
            eng = voice.render(n, p["rpm"], p["load"], (0.42 if two else 0.55) * m * g,
                               p["limiter"], p["lift"])
            pan = (-0.35 if i == 0 else 0.35) if two else 0.0      # split screen: P1 left, P2 right
            left += eng * min(1.0, 1 - pan)
            right += eng * min(1.0, 1 + pan)
        p = max(ps, key=lambda q: q["slip"] + q["speed"] * 0.01)   # tyres and wind follow the busier car

        for slot, (voices, b) in enumerate(zip(self.bots, bots + [None] * MAX_BOT_VOICES)):
            kind = b["engine"] if b else None
            if kind and kind not in voices:
                voices[kind] = engine_voice(self.sr, kind, 100 + slot * 7 + len(voices), lite=True)
            for vk, voice in voices.items():
                if vk != kind:
                    if voice.gain <= 0.0:
                        continue                # silent voice: skip the synthesis entirely
                    s = voice.render(n, voice.rpm, 0.0, 0.0)
                    pan = 0.0
                else:
                    att = 1.0 / (1.0 + b["dist"] / 12.0) ** 2
                    s = voice.render(n, b["rpm"], b["load"], 0.5 * m * g * att)
                    pan = b["pan"]
                left += s * min(1.0, 1 - pan)
                right += s * min(1.0, 1 + pan)

        spd = clamp(p["speed"] / 72.0, 0, 1)
        slip_amt = clamp((p["slip"] - 2.5) / 9.0, 0, 1) * g
        tonal = 1.0 if surface.get("grip", 1) > 0.9 else 0.25
        sq = self.squeal.render(n, slip_amt * 0.4 * m, tonal)
        road = surface.get("road_noise", 0.25) * spd * m * g * (2.2 if p.get("off") else 1.0)
        amb = self.amb.render(n, road * 0.16, 0.045 * spd * spd * m * g)
        left += sq + amb
        right += sq + amb

        if self.nch == 2:
            data = np.column_stack([np.tanh(left), np.tanh(right)]).ravel()
        else:
            data = np.tanh((left + right) * 0.5)
        return (data * 30000).astype(np.int16)

    def _take(self, n):
        """Pop n samples (per channel) off the render buffer as a Sound."""
        need = n * self.nch
        data = np.concatenate(self.acc) if len(self.acc) > 1 else self.acc[0]
        out, rest = data[:need], data[need:]
        self.acc = [rest] if len(rest) else []
        self.acc_len -= n
        return pygame.mixer.Sound(buffer=out.tobytes())

    def _fill(self, samples):
        while self.acc_len < samples:
            self.acc.append(self._render(SUB))
            self.acc_len += SUB

    def pump(self, dt=1 / 60):
        """Render a little audio every frame (no 46 ms bursts), keep one chunk playing
        and one queued. Call once per frame."""
        if not self.ok or not self.stream_on:
            return
        # amortise synthesis: render about this frame's worth of audio, capped at 2 chunks
        blocks = max(1, int(dt * self.sr * 1.3 / SUB + 0.999))
        while blocks and self.acc_len < CHUNK * 2:
            self.acc.append(self._render(SUB))
            self.acc_len += SUB
            blocks -= 1
        ch = self.stream_ch
        if not ch.get_busy():
            self._fill(CHUNK)
            ch.play(self._take(CHUNK))
            if not ch.get_busy():      # device not consuming audio: don't spin
                return
        if ch.get_queue() is None:
            self._fill(CHUNK)
            ch.queue(self._take(CHUNK))
