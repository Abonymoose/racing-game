"""Menu music, synthesized once at startup (no audio files).

A 16-bar loop at 116 BPM in A minor. The first half has a kick, off-beat hats, a rolling
pluck bass and wide detuned pads that duck under the kick. The second half adds a clap,
ghost hats and an arpeggio with ping-pong echoes. Reverb and echo tails are wrapped
round to the start, so the loop is seamless.

Pads and reverb are soft, so they are rendered at a quarter of the sample rate and
interpolated up; that keeps the whole build to a fraction of a second.
"""
import numpy as np

BPM = 116
BARS = 16
TABLE = 4096
TAIL_S = 2.5
LO = 4                    # pads / reverb run at sr / LO

# two bars per chord: pad voicing (MIDI notes) and the bass root
CHORDS_B = [                     # second loop: D minor, slower, more open
    ([50, 57, 62, 65], 26),      # Dm
    ([46, 53, 58, 62], 22),      # Bb
    ([53, 57, 60, 65], 29),      # F
    ([48, 55, 60, 64], 24),      # C
    ([50, 57, 62, 69], 26),      # Dm(add)
    ([46, 53, 58, 65], 22),      # Bb
    ([55, 58, 62, 67], 31),      # Gm
    ([57, 61, 64, 69], 33),      # A
]
CHORDS_C = [                     # third loop, for the free-roam radio: F major, laid back
    ([53, 57, 60, 64], 29),      # Fmaj7
    ([52, 55, 59, 62], 28),      # Em7
    ([50, 53, 57, 60], 26),      # Dm7
    ([48, 52, 55, 59], 24),      # Cmaj7
    ([46, 50, 53, 57], 22),      # Bbmaj7
    ([45, 48, 52, 55], 33),      # Am7
    ([55, 58, 62, 65], 31),      # Gm7
    ([55, 60, 64, 67], 24),      # C
]
CHORDS = [
    ([57, 60, 64, 71], 33),     # Am(add9)
    ([53, 57, 60, 64], 29),     # Fmaj7
    ([55, 60, 64, 67], 36),     # C
    ([55, 59, 62, 67], 31),     # G
    ([57, 60, 64, 71], 33),     # Am(add9)
    ([53, 57, 60, 65], 29),     # F
    ([50, 57, 62, 65], 26),     # Dm
    ([52, 56, 59, 64], 28),     # E
]


def _hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def _table(partials):
    """Single-cycle band-limited wave from (harmonic, amplitude) pairs."""
    ph = np.arange(TABLE) * (2 * np.pi / TABLE)
    w = sum(a * np.sin(k * ph) for k, a in partials)
    return (w / np.abs(w).max()).astype(np.float32)


def loop_score():
    """The menu loop's arrangement: (chord, parts) per bar."""
    return [(b // 2, "KHBP" if b < BARS // 2 else "KHGCBAP") for b in range(BARS)]


def build_music(sr, seed=7, variant=0, score=None):
    """Render a loop (variant 0, 1 or 2). Returns float32 stereo samples, shape (n, 2), peak ~0.85.

    score: a one-off arrangement instead of the loop (the trailer), one (chord index, parts)
    per bar. parts is a string: K kick, H hats, G ghost hats, C clap, B bass, A arp, P pads,
    R a snare roll that builds through the bar. A score isn't looped; its tail rings out."""
    bpm, chords = {0: (BPM, CHORDS), 1: (98, CHORDS_B), 2: (90, CHORDS_C)}[variant]
    loop = score is None
    score = score or loop_score()
    bars = len(score)
    arp_order = {0: (0, 2, 1, 3, 2, 0, 3, 1), 1: (0, 1, 2, 3, 1, 2, 3, 2), 2: (0, 2, 3, 1, 2, 3, 1, 3)}[variant]
    rng = np.random.default_rng(seed)
    pad_saw = _table([(k, 1 / k / (1 + (k / 5) ** 2)) for k in range(1, 10)])
    bright_saw = _table([(k, 1 / k) for k in range(1, 40)])
    dark_saw = _table([(k, 1 / k / (1 + (k / 3) ** 2)) for k in range(1, 20)])
    square = _table([(k, 1 / k / (1 + (k / 7) ** 2)) for k in range(1, 10, 2)])   # arp tops out ~2 kHz
    f32 = np.float32

    beat = 60.0 / bpm
    six = beat / 4
    bar = beat * 4
    n = int(round(bars * bar * sr))
    total = n + int((TAIL_S if loop else 4.0) * sr)
    lsr = sr / LO
    ltotal = total // LO + 2
    L = np.zeros(total, f32)
    R = np.zeros(total, f32)
    echo = np.zeros(total, f32)               # ping-pong bus (mono in)
    sendL = np.zeros(total, f32)              # reverb bus
    sendR = np.zeros(total, f32)
    padL = np.zeros(ltotal, f32)              # low-rate pad bus
    padR = np.zeros(ltotal, f32)
    ramp = np.arange(int(6 * sr), dtype=f32)

    def osc(table, f, length, rate=sr):
        inc = f * TABLE / rate
        idx = (ramp[:length] * f32(inc) + f32(rng.uniform(0, TABLE))).astype(np.int32) & (TABLE - 1)
        return table[idx]

    def put(a, b, start_s, sig, gl=1.0, gr=1.0, rate=sr):
        i = int(round(start_s * rate))
        j = min(len(a), i + len(sig))
        if j <= i:
            return
        a[i:j] += sig[:j - i] * f32(gl)
        if b is not None:
            b[i:j] += sig[:j - i] * f32(gr)

    # ---- drum samples
    t = np.arange(int(0.42 * sr)) / sr
    kf = 46 + 105 * np.exp(-t / 0.028)
    kick = np.sin(2 * np.pi * np.cumsum(kf) / sr) * np.exp(-t / 0.17)
    kick += rng.standard_normal(len(t)) * np.exp(-t / 0.0015) * 0.12
    kick = (np.tanh(kick * 1.4) * 0.8).astype(f32)

    def band_noise(length, centre, width):
        spec = np.fft.rfft(rng.standard_normal(length))
        fr = np.fft.rfftfreq(length, 1 / sr)
        x = np.fft.irfft(spec * np.exp(-((fr - centre) / width) ** 2), length)
        return x / np.abs(x).max()

    th = np.arange(int(0.09 * sr)) / sr
    hat = (band_noise(len(th), 7500, 3000) * np.exp(-th / 0.024) * 0.16).astype(f32)

    tc = np.arange(int(0.35 * sr)) / sr
    cn = band_noise(len(tc), 1500, 900)
    cenv = np.exp(-tc / 0.11)
    for off in (0.0, 0.011, 0.022):          # three quick slaps, then the tail
        k0 = int(off * sr)
        cenv[k0:k0 + int(0.006 * sr)] += 0.8
    clap = (cn * cenv * 0.32).astype(f32)

    # bass notes: bright-to-dark pluck, one cached render per pitch
    bass_cache = {}

    def bass_note(m):
        sig = bass_cache.get(m)
        if sig is None:
            ln = int(six * 2 * 0.9 * sr)
            tt = np.arange(ln) / sr
            bright = np.exp(-tt / 0.045)
            raw = osc(bright_saw, _hz(m), ln) * bright + osc(dark_saw, _hz(m), ln) * (1 - bright)
            env = np.minimum(1, tt / 0.003) * (0.55 + 0.45 * np.exp(-tt / 0.12))
            env *= np.minimum(1, (ln - np.arange(ln)) / (0.01 * sr))
            sig = bass_cache[m] = (raw * env * 0.26).astype(f32)
        return sig

    arp_cache = {}

    def arp_note(m):
        sig = arp_cache.get(m)
        if sig is None:
            ln = int(0.24 * sr)
            tt = np.arange(ln) / sr
            env = np.exp(-tt / 0.07) * np.minimum(1, tt / 0.002)
            sig = arp_cache[m] = (osc(square, _hz(m), ln) * env * 0.075).astype(f32)
        return sig

    # ---- pattern
    for b, (ci, parts) in enumerate(score):
        voicing, root = chords[ci % len(chords)]
        t0 = b * bar
        for q in range(4):
            tb = t0 + q * beat
            if "K" in parts:
                put(L, R, tb, kick, 0.9, 0.9)
            if "H" in parts:
                put(L, R, tb + beat / 2, hat, 0.55, 0.75)
            if "G" in parts:
                put(L, R, tb + six, hat, 0.28, 0.14)
                put(L, R, tb + 3 * six, hat, 0.16, 0.32)
            if "C" in parts and q in (1, 3):
                put(L, R, tb, clap, 0.85, 0.85)
                put(sendL, sendR, tb, clap, 0.6, 0.6)
        if "R" in parts:                      # snare roll: 16ths, then 32nds, getting louder
            hits = [k * six for k in range(12)] + [12 * six + k * six / 2 for k in range(8)]
            for k, off in enumerate(hits):
                g = 0.15 + 0.75 * (k / len(hits)) ** 1.5
                put(L, R, t0 + off, clap, g * 0.8, g * 0.8)
                put(sendL, sendR, t0 + off, clap, g * 0.4, g * 0.4)
        # rolling bass: straight eighths, octave up on the last one of each bar
        if "B" in parts:
            for e in range(8):
                put(L, R, t0 + e * six * 2, bass_note(root + (12 if e == 7 else 0)))
        if "A" in parts:
            tones = [v + 12 for v in voicing]
            order = arp_order
            for s in range(16):
                m = tones[order[s % 8]] + (12 if s % 8 >= 4 else 0)
                put(echo, None, t0 + s * six, arp_note(m), 1.0 if s % 4 == 0 else 0.7)

    # ---- pads (low rate): two detuned voices per note, panned apart, slow swell; one
    # held note per run of bars on the same chord
    runs = []
    for b, (ci, parts) in enumerate(score):
        if "P" not in parts:
            continue
        if runs and runs[-1][0] == ci and runs[-1][1] + runs[-1][2] == b:
            runs[-1][2] += 1
        else:
            runs.append([ci, b, 1])
    for ci, b0, nb in runs:
        voicing = chords[ci % len(chords)][0]
        hold = nb * bar
        rel = 1.4 if loop or b0 + nb < bars else 3.5
        ln = int((hold + rel) * lsr)
        tt = np.arange(ln) / lsr
        env = (np.minimum(1, tt / 0.55) * np.clip(1 - (tt - hold) / rel, 0, 1) * 0.05).astype(f32)
        for m in voicing:
            for det, gl, gr in ((-0.07, 0.85, 0.35), (0.07, 0.35, 0.85)):
                put(padL, padR, b0 * bar, osc(pad_saw, _hz(m + det), ln, lsr) * env, gl, gr, lsr)

    # kick sidechain: the pads breathe with the beat (full rate for the arp, low for pads),
    # in the bars that have a kick
    kicks = np.array([1.0 if "K" in p else 0.0 for _, p in score] + [0.0 if not loop else 1.0], f32)

    def duck_curve(count, rate):
        tt = np.arange(count, dtype=f32) / f32(rate)
        since = tt % f32(beat)
        on = kicks[np.minimum((tt / f32(bar)).astype(np.int32), bars)]
        return 1 - 0.6 * on * np.exp(-since / f32(0.12)) * np.minimum(1, since / f32(0.004))

    duck = duck_curve(total, sr)
    lduck = duck_curve(ltotal, lsr)
    padL *= lduck
    padR *= lduck

    # ---- ping-pong echo for the arp (dotted eighth)
    d = int(round(3 * six * sr))
    aL = echo * 0.8
    aR = echo * 0.8
    g = 0.5
    for k in range(1, 7):
        sh = k * d
        if sh >= total:
            break
        (aR if k % 2 else aL)[sh:] += echo[:total - sh] * f32(g)
        g *= 0.55
    soft = 0.75 + 0.25 * duck
    aL *= soft
    aR *= soft
    L += aL
    R += aR
    sendL += aL * 0.4
    sendR += aR * 0.4

    # ---- reverb (low rate): a cloud of decaying taps, then smoothed back up
    def down(x):
        m = len(x) // LO
        return x[:m * LO].reshape(m, LO).mean(axis=1)

    m = total // LO
    sl = down(sendL) + padL[:m] * 0.5
    sr_ = down(sendR) + padR[:m] * 0.5
    lowL = padL[:m].copy()
    lowR = padR[:m].copy()
    for i, tap in enumerate(np.sort(rng.uniform(0.025, 0.9, 22))):
        sh = int(tap * lsr)
        gain = f32(0.42 * np.exp(-tap / 0.38))
        wl, wr = (0.4, 1.0) if i % 2 else (1.0, 0.4)      # taps alternate sides
        lowL[sh:] += sl[:m - sh] * (gain * f32(wl))
        lowR[sh:] += sr_[:m - sh] * (gain * f32(wr))

    def up(x):
        # linear interpolation back to the full rate
        w = (np.arange(LO, dtype=f32) / f32(LO))[None, :]
        nxt = np.append(x[1:], x[-1])
        return (x[:, None] * (1 - w) + nxt[:, None] * w).ravel()

    L[:m * LO] += up(lowL)
    R[:m * LO] += up(lowR)

    # ---- seamless loop: wrap the tail onto the start, then master
    if loop:
        out = np.empty((n, 2), f32)
        out[:, 0] = L[:n]
        out[:, 1] = R[:n]
        out[:total - n, 0] += L[n:]
        out[:total - n, 1] += R[n:]
    else:
        out = np.stack([L, R], axis=1)
    np.tanh(out * f32(1.1), out=out)
    out *= f32(0.85 / max(1e-6, float(np.abs(out).max())))
    return out


if __name__ == "__main__":       # python music.py -> writes music.wav for a listen
    import time
    import wave
    t0 = time.perf_counter()
    mus = build_music(44100)
    print(f"{len(mus) / 44100:.1f} s rendered in {time.perf_counter() - t0:.2f} s")
    with wave.open("music.wav", "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes((mus * 32000).astype(np.int16).tobytes())
