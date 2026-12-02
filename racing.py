"""GREYLINE - minimal black & white pseudo-3D racer. Beat the bots.

Run:  python racing.py
"""
import bisect
import datetime
import gc
import json
import math
import os
import random
import sys
import traceback
from pathlib import Path

import pygame

import achievements as A
import garage as G
from audio import SAMPLE_RATE, Audio
from car import LAUNCH_BAND, LAUNCHES, LIMITER, Car, bot_inputs, brake_assist, collide
from config import BLACK, DIFFICULTY, FOCAL, H, MAX_SPEED, QUALITY, SEG_LEN, THEMES, W, WHITE, clamp, fmt
from cruise import CRASH_HOLD, INTRO_TIME as CRUISE_INTRO, Cruise
from highway import ROAD_NAMES, ROADS, TRAFFIC as TRAFFIC_LEVELS
from hud import HUD
from inputs import DRIVE_ACTIONS, RESERVED, Input, KeyMap
from render import Camera, Particles, Renderer, SkidBuffer
from replay import CAMERAS as REPLAY_CAMS, SPEEDS as REPLAY_SPEEDS, Recorder, tv_camera, tv_stations
from scenery import Scenery
from track import TRACK_NAMES, make_track
from inputs import key_label
from ui import ITEM_HELP, Kit, Menus

try:
    from pygame._sdl2 import video as sdl_video      # window resizing
except ImportError:          # pragma: no cover
    sdl_video = None

HERE = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
VERSION = "1.2"


def data_dir():
    """Saves live in %APPDATA%/GREYLINE (~/.greyline elsewhere), so they survive updates. Saves
    from older versions, kept next to the game, are copied over the first time."""
    base = os.environ.get("APPDATA")
    d = Path(base) / "GREYLINE" if base else Path.home() / ".greyline"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return HERE
    for name in ("settings.json", "records.json", "profile.json"):
        old, new = HERE / name, d / name
        if old.exists() and not new.exists():
            try:
                new.write_bytes(old.read_bytes())
            except OSError:
                pass
    return d


DATA = data_dir()
SETTINGS_FILE = DATA / "settings.json"
RECORDS_FILE = DATA / "records.json"
PROFILE_FILE = DATA / "profile.json"      # career stats, season in progress, daily best
PICTURES = Path.home() / "Pictures"
SHOTS_DIR = PICTURES / "GREYLINE" if PICTURES.is_dir() else DATA / "screenshots"
SHOTS_LABEL = "PICTURES / GREYLINE" if PICTURES.is_dir() else "SAVES / SCREENSHOTS"
DEFAULTS = {
    "track": "CLASSIC", "seed": 1, "surface": "ASPHALT",
    "bots": 3, "difficulty": "MEDIUM", "laps": 3, "cup": "WORLD TOUR", "camera": "CHASE",
    "minimap": True, "music": 7, "sfx": 7, "fps": False, "fullscreen": False,
    "quality": "HIGH", "fps_cap": 120, "vsync": True, "window": "auto", "sv": 2,
    "split": "TOP / BOTTOM", "keys": None,
    "hud": "FULL", "units": "KM/H", "motion": True, "vibration": True, "assist": "OFF",
    "road": "MOTORWAY", "traffic": "NORMAL", "radio": True, "cruise_surface": "ASPHALT",
    "duo_mode": "RACE", "duo_bots": 3, "cycle": "NORMAL", "resolution": "720P",
}
FPS_CAPS = [30, 60, 120, 144, 240, "OFF"]
SIDE_LENS = 0.65                       # side-by-side views get a wider lens (shorter focal length)
WINDOW_SIZES = ["1280x720", "1600x900", "1920x1080", "2560x1440", "3200x1800", "3840x2160"]
RESOLUTIONS = {"720P": (1280, 720), "900P": (1600, 900), "1080P": (1920, 1080), "1440P": (2560, 1440)}

DRIVER_NAMES = ["VOSS", "KADE", "MORI", "SALO", "REYES", "BRANDT", "OKAFOR", "PERRIN",
                "NAKA", "HALE", "DUARTE", "FINCH", "IVERS", "LUND"]
POINTS = [25, 18, 15, 12, 10, 8]
CIRCUITS = TRACK_NAMES[:-1]
CUPS = {
    "WORLD TOUR": [("CLASSIC", "DAY"), ("HAIRPINS", "DIRT"), ("SPEEDWAY", "NIGHT"),
                   ("FIGURE 8", "SNOW"), ("GRAND PRIX", "ASPHALT")],
    "ASPHALT CUP": [(name, "ASPHALT") for name in ("CLASSIC", "SPEEDWAY", "HAIRPINS", "FIGURE 8",
                                                   "GRAND PRIX")],
    "OPEN SERIES": [("COASTLINE", "DAY"), ("CITY LOOP", "NIGHT"), ("TWISTER", "DIRT"),
                    ("RING", "RAIN"), ("GRAND PRIX", "SNOW")],
    "NIGHT SERIES": [(name, "NIGHT") for name in ("GRAND PRIX", "CITY LOOP", "HAIRPINS", "RING",
                                                   "SPEEDWAY")],
    "WET SEASON": [(name, "RAIN") for name in ("CITY LOOP", "COASTLINE", "HAIRPINS", "TWISTER",
                                                "CLASSIC")],
    "WILDCARD": None,        # five random tracks and surfaces, drawn when the season starts
}

ERROR_RATE = {"EASY": 0.10, "MEDIUM": 0.06, "HARD": 0.035}   # bot mistakes per corner
LIGHT_MARKS = (1.0, 2.0, 3.0)          # red, red, green (seconds into the countdown)
RETRY_MARKS = (0.45, 0.9, 1.35)        # quicker countdown for time-trial retries
RUN_COOLDOWN = 2.0                     # coast after the line before the next attempt
RESULTS_DELAY = 1.5                    # the finish moment plays before the results appear
INTRO_TIME = 3.2                       # broadcast-style camera sweep before the lights (skippable)
RECORD_VERSION = 2                     # v2 = standing-start runs (v1 flying laps don't compare)


def ordinal(n):
    return {1: "1ST", 2: "2ND", 3: "3RD"}.get(n, f"{n}TH")


def record_key(track, surface):
    return f"{track.name}|{surface}"


# ---------------------------------------------------------------- race
class Race:
    def __init__(self, track, settings, mode="race", demo=False, record=None, drivers=None,
                 player_build=None, player_builds=None):
        """drivers: optional [(name, skill offset, build)] for the bots, pole position first.
        player_builds: one build per human (two = split-screen); player_build = one human."""
        self.track = track
        self.demo = demo
        self.mode = mode
        self.surface = THEMES[settings["surface"]]
        trial = mode == "trial"
        self.laps = 999 if (demo or trial) else settings["laps"]
        nbots = 4 if demo else (0 if trial else settings["bots"])
        skill, caution = DIFFICULTY["MEDIUM" if demo else settings["difficulty"]]

        if player_builds is None:
            player_builds = [player_build or G.STARTER]
        humans = 0 if demo else (1 if trial else len(player_builds))
        # 2-wide staggered grid behind the line; the players start at the back
        total = nbots + humans
        slots = []
        for k in range(total):
            row, col = divmod(k, 2)
            slots.append(((track.n - 2 - row * 3 - col) % track.n, -3.5 if col == 0 else 3.5))
        if trial:
            slots = [((track.n - 2) % track.n, 0.0)]

        if drivers is None:
            drivers = [(name, -0.01 * k, G.random_build())
                       for k, name in enumerate(random.sample(DRIVER_NAMES, nbots))]
        self.player_build = player_builds[0]
        self.cars = []
        for k in range(nbots):
            name, offset, build = drivers[k]
            c = Car(track, *slots[k], name, build=build)
            c.skill = skill + offset + random.uniform(-0.01, 0.01)
            c.error_rate = ERROR_RATE["MEDIUM" if demo else settings["difficulty"]]
            c.caution = caution * random.uniform(0.95, 1.08)
            self.cars.append(c)
        self.players = []
        for h in range(humans):
            name = "YOU" if humans == 1 else f"P{h + 1}"
            p = Car(track, *slots[nbots + h], name, is_player=True, build=player_builds[h])
            p.human = h
            self.players.append(p)
            self.cars.append(p)
        self.player = self.players[0] if self.players else None
        self.first_finish = None   # two players: race time when the first one took the flag

        self.skids = SkidBuffer()
        self.particles = Particles(QUALITY[settings.get("quality", "HIGH")]["particles"])
        self.state = "race" if demo else ("lights" if trial else "intro")
        self.intro_t = 0.0
        self.lap_log = []        # (player index, lap time) for the app's track records
        self.marks = LIGHT_MARKS
        self.lights_t = 0.0
        self.race_time = 0.0
        self.events = []       # (sound name, volume, player index or None) for the app
        self.ui_events = []    # (text, sub, big, player index or None) banners for the HUD
        self.fastest = None
        self.final_order = None  # standings frozen when the player takes the flag
        self.launch_events = []  # (player index, "perfect"/"spin"/"bog") for the app

        # time trial: every lap is a standing-start run racing the ghost of the best run
        self.record_time = record["time"] if record else None
        self.set_ghost(record["ghost"] if record else None)
        self.rec = []
        self.rec_prog = -1e9
        self.new_record = None
        self.delta = None
        self.sector = 0          # time trial: sector splits at each third of the lap
        self.ghost_pose = None
        self.run = 1
        self.last_run = None
        self.done_t = None       # seconds since this run crossed the line
        self.restarted = False   # tells the app to fade/snap the camera
        self.frame = 0
        self.recorder = None if (demo or trial) else Recorder(self)

    def restart_run(self):
        """Time trial: back to the line for a fresh attempt, ghost alongside."""
        n = self.track.n
        self.player = Car(self.track, (n - 2) % n, 0.0, "YOU", is_player=True, build=self.player_build)
        self.player.human = 0
        self.players = [self.player]
        self.cars = [self.player]
        self.state = "lights"
        self.marks = RETRY_MARKS
        self.lights_t = 0.0
        self.race_time = 0.0
        self.player.wrong_way = 0.0
        self.rec = []
        self.rec_prog = -1e9
        self.delta = None
        self.sector = 0
        self.done_t = None
        self.skids.clear()
        self.particles.items.clear()
        self.run += 1
        self.restarted = True
        self.update_trial()

    def set_ghost(self, samples):
        self.ghost = samples
        if samples:
            self.ghost_prog = [s[0] for s in samples]
            self.ghost_time = [s[1] for s in samples]

    def standings(self):
        return sorted(self.cars, key=lambda c: (0, c.finish_time) if c.finish_time is not None
                      else (1, -c.progress))

    def lights(self):
        """(number of red lamps lit, green lit) or None when hidden."""
        if self.demo or self.state == "intro":
            return None
        if self.state == "lights":
            reds = (self.lights_t >= self.marks[0]) + (self.lights_t >= self.marks[1])
            return reds, False
        if self.race_time < 1.2:
            return 0, True
        return None

    def skip_intro(self):
        if self.state == "intro":
            self.intro_t = INTRO_TIME
            self.state = "lights"

    def respawn_player(self, who=0):
        if self.mode == "trial":
            self.events.append(("back", 1.0, 0))
            self.restart_run()
            return
        if who < len(self.players) and self.state != "lights":
            p = self.players[who]
            if p.finish_time is None:
                p.respawn()
                p.wrong_way = 0.0
                self.rec_prog = -1e9

    @property
    def wrong_way(self):
        return self.player.wrong_way if self.player else 0.0

    def lead_human(self):
        live = [p for p in self.players if p.finish_time is None] or self.players
        return max(live, key=lambda p: p.progress) if live else None

    def banner(self, text, sub="", big=True, who=None):
        self.ui_events.append((text, sub, big, who))

    # ------------------------------------------------------------ update
    def update(self, dt, controls):
        """controls: one (throttle, brake, steer, handbrake) per human (or one tuple)."""
        self._step(dt, controls)
        if self.recorder is not None:
            self.recorder.record(self, dt)

    def _step(self, dt, controls):
        self.frame += 1
        if controls is not None and not isinstance(controls, list):
            controls = [controls]
        if self.state == "intro":
            self.intro_t += dt
            for car in self.cars:
                car.rev(dt, 0.0)
            if self.intro_t >= INTRO_TIME:
                self.state = "lights"
            return
        if self.state == "lights":
            prev = self.lights_t
            self.lights_t += dt
            for mark, ev in zip(self.marks, ("red", "red", "green")):
                if prev < mark <= self.lights_t:
                    self.events.append((ev, 1.0, None))
            for car in self.cars:       # rev on the grid
                car.rev(dt, controls[car.human][0] if car.is_player else random.random() < 0.4)
            if self.lights_t >= self.marks[2]:
                self.state = "race"
                self.banner("GO!", "", True)
                self.launch_cars()
            return

        if self.done_t is not None:     # time trial: coast past the line, then retry
            self.done_t += dt
            if self.done_t >= RUN_COOLDOWN:
                self.restart_run()
                return

        self.race_time += dt
        surf = self.surface
        self.update_drafts(dt)
        lead = self.lead_human()
        for car in self.cars:
            hb = False
            if car.is_player and car.finish_time is None and self.done_t is None:
                inputs = controls[car.human]
                hb = inputs[3]
            else:
                inputs = bot_inputs(car, self.cars, lead, dt,
                                    rubber=not self.demo and not car.is_player, surface=surf)
                if car.is_player:          # autopilot cool-down after finishing
                    car.top_mul = 0.6 if self.done_t is None else 0.45
            laps_before = car.laps_done
            car.update(dt, *inputs, self.race_time, self.skids, self.laps, surf)
            self.emit_particles(car, hb)

            if car.laps_done > laps_before and car.lap_times:
                lap = car.lap_times[-1]
                if car.is_player and lap <= min(car.lap_times):
                    # your best lap so far, sample by sample, for the live lap delta
                    start = car.lap_start - lap
                    car.best_rel = [t - start for t in car.split]
                new_fastest = self.fastest is None or lap < self.fastest[0]
                if new_fastest:
                    self.fastest = (lap, car)
                if car.is_player:
                    self.on_player_lap(car, new_fastest)
            if car.wall_hit > 3:
                self.particles.sparks(car.x, car.z, car.vx, car.vz, 5)
            if car.is_player:
                if car.wall_hit > 4:
                    self.events.append(("thud", min(1.0, car.wall_hit / 25), car.human))
                elif car.wall_hit > 0.8 and self.frame % 12 == 0:
                    self.events.append(("scrape", 0.6, car.human))

        for i, a in enumerate(self.cars):
            for b in self.cars[i + 1:]:
                imp = collide(a, b)
                if imp > 2:
                    self.particles.sparks((a.x + b.x) / 2, (a.z + b.z) / 2, a.vx, a.vz, 8)
                    for c in (a, b):
                        if c.is_player:
                            self.events.append(("thud", min(1.0, imp / 15), c.human))

        self.particles.update(dt)
        for p in self.players:
            if p.finish_time is None:
                tx, tz = self.track.tangent[p.idx]
                p.wrong_way = p.wrong_way + dt if p.vx * tx + p.vz * tz < -3 else 0.0
        # two players: the race ends when both are home, or 25 s after the first one
        if self.state == "race" and len(self.players) > 1 and self.first_finish is not None:
            if all(p.finish_time is not None for p in self.players) or \
                    self.race_time - self.first_finish > 25:
                self.state = "finished"
                self.events.append(("finish", 1.0, None))
        if self.mode == "trial":
            self.update_trial()

    def launch_cars(self):
        """Green light: revs in the band = a perfect start; over-revving spins the wheels."""
        lo, hi = LAUNCH_BAND
        for c in self.cars:
            if c.is_player:
                kind = "perfect" if lo <= c.rpm <= hi else ("spin" if c.rpm > 7000 else
                                                             ("bog" if c.rpm < 3000 else None))
            else:
                roll = random.random()
                kind = "perfect" if roll < 0.3 else ("spin" if roll < 0.38 else None)
            if kind:
                c.launch = (kind, LAUNCHES[kind][1])
            if c.is_player and kind:
                text = {"perfect": "PERFECT START", "spin": "WHEELSPIN", "bog": "BOGGED DOWN"}[kind]
                self.banner(text, "", False, c.human)
                self.launch_events.append((c.human, kind))

    def update_drafts(self, dt):
        """Slipstream: tucked in close behind another car = less drag (for everyone)."""
        cars = self.cars
        for c in cars:
            best = 0.0
            if c.speed > 20:
                for o in cars:
                    if o is c:
                        continue
                    ox, oz = math.cos(o.a), math.sin(o.a)
                    dx, dz = c.x - o.x, c.z - o.z
                    back = -(dx * ox + dz * oz)            # distance behind o
                    if 3.0 < back < 30.0:
                        side = abs(dx * oz - dz * ox)
                        width = 1.8 + back * 0.05
                        if side < width:
                            best = max(best, (1 - back / 30) ** 0.7 * (1 - side / width))
            c.draft += (best - c.draft) * min(1.0, dt * 3)

    def emit_particles(self, car, handbrake):
        th = self.surface
        spd = car.speed
        if car.launch and car.launch[0] == "spin" and random.random() < 0.7:
            wx, wz = random.choice(car.rear_wheels())         # wheelspin off the line
            self.particles.emit(wx, wz, car.vx * 0.3, car.vz * 0.3, th["smoke"], 0.3, 1.0)
        if spd < 6:
            return
        near_player = car.is_player or self.demo or any(
            abs(car.x - p.x) + abs(car.z - p.z) < 150 for p in self.players)
        if not near_player:
            return
        if car.drifting or (handbrake and spd > 10):
            # more slide, more smoke; bots puff less so the screen stays readable
            amount = max(0.15, min(1.0, (car.slip - 3.0) / 8.0)) * (1.0 if car.is_player else 0.5)
            for wx, wz in car.rear_wheels():
                if random.random() < 0.4 * amount:
                    self.particles.emit(wx, wz, car.vx, car.vz, th["smoke"], 0.28, 1.0)
        if th.get("rain") and spd > 12 and random.random() < 0.55 * min(1.0, spd / 50):
            # wet road: a fine spray off the rear tyres
            wx, wz = random.choice(car.rear_wheels())
            self.particles.emit(wx, wz, car.vx * 0.6, car.vz * 0.6, th["smoke"], 0.22, 0.45, rise=0.9,
                                opacity=0.32)
        if th["dust"] and spd > 14 and random.random() < 0.3:
            wx, wz = random.choice(car.rear_wheels())
            self.particles.emit(wx, wz, car.vx, car.vz, (150, 150, 150), 0.5, 1.2, rise=0.8)
        if car.off_track and spd > 10 and random.random() < 0.5:
            wx, wz = random.choice(car.rear_wheels())
            self.particles.emit(wx, wz, car.vx, car.vz, th["smoke"], 0.45, 0.8, rise=1.6)

    def on_player_lap(self, car, fastest):
        lap = car.lap_times[-1]
        if self.mode == "trial":
            # run over: freeze the time, coast for a moment, then back to the line
            samples, self.rec = self.rec, []
            self.rec_prog = -1e9
            self.last_run = lap
            self.done_t = 0.0
            self.delta = None
            if self.record_time is None or lap < self.record_time:
                diff = None if self.record_time is None else lap - self.record_time
                self.record_time = lap
                self.new_record = {"v": RECORD_VERSION, "time": lap, "ghost": samples}
                self.pending_ghost = samples       # swapped in for the next run
                self.banner("NEW RECORD", fmt(lap) + (f"   -{abs(diff):.3f}" if diff is not None else ""))
                self.events.append(("record", 1.0, 0))
            else:
                self.banner(fmt(lap), f"+{lap - self.record_time:.3f}")
                self.events.append(("lap", 1.0, 0))
            return
        who = car.human
        if car.finish_time is not None and self.state == "race":
            if len(self.players) == 1:
                self.state = "finished"
                self.events.append(("finish", 1.0, who))
            else:
                if self.first_finish is None:
                    self.first_finish = self.race_time
                pos = self.standings().index(car) + 1
                self.banner("FINISHED", ordinal(pos), True, who)
                self.events.append(("lap", 1.0, who))
        if car.is_player:
            self.lap_log.append((who, lap))
        if car.finish_time is None:
            self.events.append(("lap", 1.0, who))
            left = self.laps - car.laps_done
            self.banner("FINAL LAP" if left == 1 else f"LAP {car.laps_done + 1}", fmt(lap), True, who)
            if fastest and car.laps_done > 1:
                self.banner("FASTEST LAP", "", False, who)

    def update_trial(self):
        p = self.player
        n = self.track.n
        running = self.state == "race" and self.done_t is None
        if self.state == "lights" and getattr(self, "pending_ghost", None):
            self.set_ghost(self.pending_ghost)      # new best becomes the ghost for this run
            self.pending_ghost = None
        run_time = self.race_time if self.state == "race" else 0.0
        run_prog = p.progress
        # record this run (progress kept monotonic so it can be searched)
        if running and self.frame % 2 == 0 and run_prog > self.rec_prog:
            self.rec_prog = run_prog
            self.rec.append((round(run_prog, 1), round(run_time, 3),
                             round(p.x, 2), round(p.z, 2), round(p.a, 3)))
        self.ghost_pose = None
        self.delta = None
        if not self.ghost:
            return
        # ghost position at the same time into the run (it waits on the grid during lights)
        i = bisect.bisect_left(self.ghost_time, run_time)
        if i == 0:
            g = self.ghost[0]
            self.ghost_pose = (g[2], g[3], g[4])
        elif i < len(self.ghost):
            a, b = self.ghost[i - 1], self.ghost[i]
            u = (run_time - a[1]) / max(1e-6, b[1] - a[1])
            ang = a[4] + math.remainder(b[4] - a[4], 2 * math.pi) * u
            self.ghost_pose = (a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u, ang)
        if not running:
            return
        lap_time, lap_prog = run_time, run_prog
        # live delta: how long the ghost took to reach the same spot
        j = bisect.bisect_left(self.ghost_prog, lap_prog)
        if 0 < j < len(self.ghost):
            a, b = self.ghost[j - 1], self.ghost[j]
            u = (lap_prog - a[0]) / max(1e-6, b[0] - a[0])
            self.delta = lap_time - (a[1] + (b[1] - a[1]) * u)
        if self.sector < 2 and lap_prog >= (self.sector + 1) * n / 3:
            self.sector += 1
            if self.delta is not None:
                self.banner(f"SECTOR {self.sector}", f"{self.delta:+.3f}", False)


# ---------------------------------------------------------------- events
def daily_event(day=None):
    """Today's race: the same random track, surface and grid for everyone."""
    day = day or datetime.date.today()
    rng = random.Random(day.toordinal() * 7919)
    return dict(track="RANDOM", seed=rng.randint(1, 99999), surface=rng.choice(list(THEMES)),
                bots=5, difficulty=rng.choice(["MEDIUM", "HARD"]), laps=3,
                date=day.isoformat(), names=rng.sample(DRIVER_NAMES, 5),
                builds=[G.random_build(rng) for _ in range(5)])


def new_championship(cup, bots, difficulty, laps):
    rng = random.Random()
    if CUPS[cup] is None:
        rounds = [{"track": "RANDOM", "seed": rng.randint(1, 99999), "surface": rng.choice(list(THEMES))}
                  for _ in range(5)]
    else:
        rounds = [{"track": t, "seed": 1, "surface": sf} for t, sf in CUPS[cup]]
    names = rng.sample(DRIVER_NAMES, bots)
    offsets = [-0.01 * k for k in range(bots)]          # a pecking order, shuffled across names
    rng.shuffle(offsets)
    drivers = [{"name": "YOU", "player": True, "pts": 0, "wins": 0, "skill": 0.0}]
    drivers += [{"name": n, "player": False, "pts": 0, "wins": 0, "skill": o, "build": G.random_build(rng)}
                for n, o in zip(names, offsets)]
    return {"cup": cup, "rounds": rounds, "round": 0, "bots": bots, "difficulty": difficulty,
            "laps": laps, "drivers": drivers, "results": [], "last": {}}


def champ_order(champ):
    return sorted(champ["drivers"], key=lambda d: (-d["pts"], -d["wins"], not d["player"]))


# ---------------------------------------------------------------- menus
HOME_ITEMS = [("PLAY", "RACE  ·  FREE ROAM  ·  2 PLAYERS", False), ("GARAGE", "BODY  ·  ENGINE  ·  TYRES", False),
              ("ACHIEVEMENTS", "", False), ("SETTINGS", "SOUND  ·  DISPLAY", False),
              ("QUIT", "TO DESKTOP", False)]
MODES = ["quick", "duo", "cruise", "champ", "trial", "daily"]
MENU_MODES = ("home", "setup", "settings", "controls", "hub", "podium", "garage", "achievements")
SHOTS = (                      # attract-mode camera: (camera, yaw offset, look at car, extra distance)
    ("FAR", 0.0, False, 0.0),
    ("CHASE", 2.55, True, 1.5),
    ("FAR", 0.8, True, -2.5),
    ("CHASE", -1.4, True, 0.5),
    ("CHASE", math.pi, True, 3.0),
)

TRACK_ROW = ("TRACK", "track", TRACK_NAMES)
SEED_ROW = ("SEED", "seed", None)
SURFACE_ROW = ("SURFACE", "surface", list(THEMES))
BOTS_ROW = ("BOTS", "bots", [1, 2, 3, 4, 5])
DIFF_ROW = ("DIFFICULTY", "difficulty", ["EASY", "MEDIUM", "HARD"])
LAPS_ROW = ("LAPS", "laps", [1, 3, 5, 10])
CAR_ROW = ("CAR", "car", None)
P1_CAR_ROW = ("P1 CAR", "car", None)
P2_CAR_ROW = ("P2 CAR", "car2", None)
ROAD_ROW = ("ROAD", "road", ROAD_NAMES)
TRAFFIC_ROW = ("TRAFFIC", "traffic", list(TRAFFIC_LEVELS))
CRUISE_SURFACE_ROW = ("SURFACE", "cruise_surface", list(THEMES))
RADIO_ROW = ("RADIO", "radio", [True, False])
CYCLE_ROW = ("DAY & WEATHER", "cycle", ["NORMAL", "FAST", "SLOW", "OFF"])
SPLITS = ["TOP / BOTTOM", "SIDE BY SIDE"]
SETUP_ITEMS = {
    "quick": [CAR_ROW, TRACK_ROW, SEED_ROW, SURFACE_ROW, BOTS_ROW, DIFF_ROW, LAPS_ROW, ("START RACE", None, None)],
    "duo": [P1_CAR_ROW, P2_CAR_ROW, ("MODE", "duo_mode", ["RACE", "FREE ROAM"]), ("SPLIT SCREEN", "split", SPLITS),
            TRACK_ROW, SEED_ROW, SURFACE_ROW, ("BOTS", "duo_bots", [0, 1, 2, 3, 4, 5]), DIFF_ROW, LAPS_ROW,
            ROAD_ROW, TRAFFIC_ROW, CRUISE_SURFACE_ROW, CYCLE_ROW, ("START RACE", None, None),
            ("START DRIVING", None, None)],
    "cruise": [CAR_ROW, ROAD_ROW, TRAFFIC_ROW, CRUISE_SURFACE_ROW, CYCLE_ROW, RADIO_ROW, ("START DRIVING", None, None)],
    "trial": [CAR_ROW, TRACK_ROW, SEED_ROW, SURFACE_ROW, ("START TRIAL", None, None)],
    "daily": [CAR_ROW, TRACK_ROW, SURFACE_ROW, BOTS_ROW, DIFF_ROW, LAPS_ROW, ("START DAILY RACE", None, None)],
    "champ": [CAR_ROW, ("CUP", "cup", list(CUPS)), BOTS_ROW, DIFF_ROW, LAPS_ROW,
              ("START CHAMPIONSHIP", None, None)],
}
SETUP_TITLES = {"quick": "QUICK RACE", "trial": "TIME TRIAL", "daily": "DAILY RACE",
                "champ": "CHAMPIONSHIP", "duo": "2 PLAYERS", "cruise": "FREE ROAM"}
SETTINGS_GAPS = ("MOTION FX", "VIBRATION", "SFX", "HIGHWAY")
PAUSE_ITEMS = ["RESUME", "RESTART", "PHOTO MODE", "SETTINGS", "QUIT RACE"]
PHOTO_SCALE = 2                         # photo mode saves 2560 x 1440
CRUISE_PAY = 40                         # credits per kilometre of free roam
CRUISE_ROAD_TYPES = ROADS
CAMERA_ORDER = ["CHASE", "FAR", "BUMPER"]


def settings_items(window_opts, in_race=False):
    rows = [
        ("CAMERA", "camera", ["CHASE", "FAR", "BUMPER"]),
        ("HUD", "hud", ["FULL", "CLEAN"]),
        ("MINIMAP", "minimap", [True, False]),
        ("UNITS", "units", ["KM/H", "MPH"]),
        ("MOTION FX", "motion", [True, False]),
        ("ASSIST", "assist", ["OFF", "BRAKING"]),
        ("VIBRATION", "vibration", [True, False]),
        ("MUSIC", "music", list(range(11))),
        ("SFX", "sfx", list(range(11))),
        ("QUALITY", "quality", list(QUALITY)),
        ("FPS CAP", "fps_cap", FPS_CAPS),
        ("VSYNC", "vsync", [True, False]),
        ("SHOW FPS", "fps", [False, True]),
        ("WINDOW", "window", window_opts),
        ("RESOLUTION", "resolution", list(RESOLUTIONS)),
        ("FULLSCREEN", "fullscreen", [False, True]),
        ("SPLIT SCREEN", "split", SPLITS),
        ("HIGHWAY", "road", ROAD_NAMES),
        ("CONTROLS", None, None),
        ("TUTORIAL", None, None),
        ("ABOUT", None, None),
        ("BACK", None, None),
    ]
    if in_race:                                # from the pause menu: no tutorial mid-race
        rows = [r for r in rows if r[0] != "TUTORIAL"]
    return rows


def parse_size(text):
    w, h = text.split("x")
    return int(w), int(h)


def window_sizes():
    """Window sizes that fit on the desktop (16:9, so the 1280x720 frame scales cleanly),
    plus a first-run default: the largest that leaves some desktop showing."""
    try:
        dw, dh = pygame.display.get_desktop_sizes()[0]
    except (pygame.error, IndexError, AttributeError):
        return WINDOW_SIZES[:1], WINDOW_SIZES[0]
    fit = [s for s in WINDOW_SIZES if parse_size(s)[0] <= dw and parse_size(s)[1] < dh] or WINDOW_SIZES[:1]
    roomy = [s for s in fit if parse_size(s)[1] <= dh * 0.86] or fit[:1]
    return fit, roomy[-1]


def load_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    """Write to a temporary file first, so a crash mid-save can't corrupt the old one."""
    try:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")))
        os.replace(tmp, path)
    except OSError:
        pass


def load_settings():
    s = dict(DEFAULTS)
    data = load_json(SETTINGS_FILE)
    rows = [row for items in SETUP_ITEMS.values() for row in items] + settings_items(WINDOW_SIZES)
    for _, key, opts in rows:
        if key and opts and data.get(key) in opts:
            s[key] = data[key]
    if isinstance(data.get("seed"), int) and 1 <= data["seed"] <= 99999:
        s["seed"] = data["seed"]
    if "sfx" not in data and data.get("volume") in range(11):     # one volume before music
        s["sfx"] = data["volume"]
    if data.get("sv", 1) < 2:
        s["music"] = DEFAULTS["music"]
    if isinstance(data.get("keys"), dict):
        s["keys"] = data["keys"]
    return s


def load_profile():
    data = load_json(PROFILE_FILE)
    raw = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    stats = {k: int(raw.get(k, 0)) if isinstance(raw.get(k, 0), int) else 0
             for k in ("races", "wins", "podiums", "titles")}
    champ = data.get("champ")
    try:
        assert champ["cup"] in CUPS and 0 <= champ["round"] <= len(champ["rounds"])
        assert all(r["track"] in TRACK_NAMES and r["surface"] in THEMES for r in champ["rounds"])
        assert sum(d["player"] for d in champ["drivers"]) == 1
        for d in champ["drivers"]:
            d["pts"], d["wins"], d["skill"] = int(d["pts"]), int(d["wins"]), float(d["skill"])
            G.migrate(d.get("build"))
            if not d["player"] and not G.valid_build(d.get("build")):
                d["build"] = G.random_build()
        champ.setdefault("last", {})
        champ.setdefault("results", [])
    except (AssertionError, KeyError, TypeError, ValueError):
        champ = None
    daily = data.get("daily") if isinstance(data.get("daily"), dict) else None
    credits = data.get("credits") if isinstance(data.get("credits"), int) and data["credits"] >= 0 else 0
    if data.get("pv", 1) < 2:
        credits += G.START_CREDITS             # one-time grant, so the garage isn't just a wish list
    raw = data.get("owned") if isinstance(data.get("owned"), dict) else {}
    owned = {}
    for slot in G.SLOTS:
        have = raw.get(slot) if isinstance(raw.get(slot), list) else []
        owned[slot] = [p for p in G.PARTS[slot] if p in have or p == G.STARTER[slot]]
    build = G.migrate(data.get("build"))
    if not (G.valid_build(build) and all(build[sl] in owned[sl] for sl in G.SLOTS)):
        build = dict(G.STARTER)
    build2 = G.migrate(data.get("build2"))
    if not (G.valid_build(build2) and all(build2[sl] in owned[sl] for sl in G.SLOTS)):
        build2 = dict(G.STARTER)
    ach = data.get("ach") if isinstance(data.get("ach"), dict) else {}
    ach = {k: v for k, v in ach.items() if k in A.BY_ID}
    wins_on = [x for x in data.get("wins_on", []) if x in THEMES] if isinstance(data.get("wins_on"), list) else []
    tutorial = data.get("tutorial") if data.get("tutorial") in ("done", "skipped") else None
    raced_on = [x for x in data.get("raced_on", []) if x in CIRCUITS] if isinstance(data.get("raced_on"), list) else []
    best_laps = {k: float(v) for k, v in data.get("best_laps", {}).items()
                 if isinstance(v, (int, float)) and v > 0} if isinstance(data.get("best_laps"), dict) else {}
    raw = data.get("cruise") if isinstance(data.get("cruise"), dict) else {}
    cruise = {k: float(raw.get(k, 0)) if isinstance(raw.get(k, 0), (int, float)) else 0.0
              for k in ("best", "total", "runs")}
    return {"pv": 2, "stats": stats, "champ": champ, "daily": daily, "credits": credits, "owned": owned,
            "cruise": cruise,
            "build": build, "build2": build2, "ach": ach, "wins_on": wins_on, "tutorial": tutorial,
            "raced_on": raced_on, "best_laps": best_laps,
            "streak": data["streak"] if isinstance(data.get("streak"), dict) else {}}


def make_icon(size=32):
    """The GREYLINE sun: a white disc on black, striped across its lower half."""
    k = 8
    n = size * k
    big = pygame.Surface((n, n))
    big.fill((0, 0, 0))
    pygame.draw.circle(big, (255, 255, 255), (n / 2, n / 2), n * 0.42)
    for i in range(4):
        pygame.draw.rect(big, (0, 0, 0), (0, n * (0.52 + i * 0.1), n, n * (0.025 + i * 0.013)))
    return pygame.transform.smoothscale(big, (size, size))


class App:
    def __init__(self):
        self.settings = load_settings()
        self.records = load_json(RECORDS_FILE)
        self.profile = load_profile()
        pygame.display.set_icon(make_icon())
        self.last_gear = {}
        self.screen = None
        self.window_opts, best = window_sizes()
        if self.settings["window"] not in self.window_opts:      # first run, or a smaller desktop
            self.settings["window"] = best
        self.open_window()
        pygame.display.set_caption("GREYLINE")
        pygame.mouse.set_visible(False)
        self.clock = pygame.time.Clock()
        self.kit = Kit(self.screen)
        self.menus = Menus(self.kit)

        # splash while the heavy stuff (music, tracks, scenery, skies) builds
        for a in (60, 140, 255):
            self.menus.splash(a, 0.0)
            pygame.display.flip()
            pygame.event.pump()
            pygame.time.wait(30)
        self.audio = Audio()              # renders the music loop on a thread meanwhile
        self.audio.set_volume(self.settings["sfx"])
        self.audio.set_music_volume(self.settings["music"])
        self.track_cache = {}         # (name, seed) -> (track, scenery)
        self.pending_track = None     # debounce timer for seed scrolling
        self.kind = "quick"           # the event being set up / raced
        self.track, scenery = self.get_track(self.settings["track"], self.settings["seed"])
        self.surface = self.settings["surface"]
        self.renderer = Renderer(self.screen, self.track, self.surface, scenery, self.settings["quality"])
        # build every circuit and every surface's sky now, so menu changes are instant
        steps = len(CIRCUITS) + len(THEMES)
        for i, name in enumerate(CIRCUITS):
            self.get_track(name, 1)
            self.loading((i + 1) / steps)
        for i, theme in enumerate(THEMES):
            self.renderer.set_theme(theme)
            self.loading((len(CIRCUITS) + i + 1) / steps)
        self.renderer.set_theme(self.surface)
        self.hud = HUD(self.kit)
        self.huds = [self.hud, HUD(self.kit)]          # one per player (split screen)
        self.keymap = KeyMap(self.settings.get("keys"))
        self.ctl_tab, self.ctl_sel, self.ctl_capture = "solo", 0, False
        self.apply_key_prompts()
        self.input = Input()
        self.toast = None            # (title, sub, age)
        self.toast_queue = []
        self.settings_ret = "home"   # settings opened from the title screen or the pause menu
        self.wipe_t = None           # slanted wipe between screens
        self.shots_dir = SHOTS_DIR
        self.tut = None              # tutorial progress
        if self.input.connected:
            self.toast = ("CONTROLLER READY", self.input.pads[0].name.upper(), 0.0)
        self.cam = Camera()
        self.cams = [self.cam, Camera()]
        self.shakes = [0.0, 0.0]
        self.prev_yaw = 0.0
        self.t = 0.0
        self.dt = 1 / 60
        self.fade = 255.0
        self.cut = 0.0               # attract-mode camera cut (brief dip)
        self.pause_bg = None
        self.results_t = None
        self.points = None           # championship points from the last race
        self.menu_bg = None
        self.frame = 0
        self.race = None
        self.focus = None
        self.shot = 0
        self.shot_t = 0.0
        self.mode = "home"
        self.mode_t = 0.0
        self.sel = 0
        self.home_sel = 0
        self.popup = None            # mode select over the home screen: {"sel", "since"}
        self.popup_sel = 0
        self.dialog = None           # confirm box: {"title", "sub", "options", "sel", "since", "action"}
        self.cal_rounds = []
        self.podium_data = None
        self.reward = None           # results-screen credits line
        self.podium_bonus = ""
        self.garage_ret = "home"
        self.garage_key = "build"    # whose car the garage is editing (build / build2)
        self.garage_slot = 0
        self.garage_view = {}        # slot -> part being looked at
        self.go_home()
        self.fade = 255.0
        if self.profile.get("tutorial") is None and self.profile["stats"]["races"] == 0:
            self.offer_tutorial()
        gc.collect()
        gc.freeze()          # long-lived track/scenery data stops being rescanned by the GC

    def loading(self, frac):
        self.menus.splash(255, frac)
        pygame.display.flip()
        pygame.event.pump()

    # ----------------------------------------------------------- window
    def open_window(self):
        """The display is the chosen RESOLUTION; everything but the 3D world is drawn at 1280x720
        (self.screen) and scaled up to it."""
        flags = pygame.SCALED | pygame.RESIZABLE | (pygame.FULLSCREEN if self.settings["fullscreen"] else 0)
        size = RESOLUTIONS.get(self.settings.get("resolution", "720P"), (W, H))
        try:
            display = pygame.display.set_mode(size, flags, vsync=1 if self.settings["vsync"] else 0)
        except pygame.error:
            display = pygame.display.set_mode(size, flags)      # no vsync available here
        self.display = display
        self.k = display.get_width() / W
        self.hires_frame = False
        if self.k > 1.01:
            self.screen = pygame.Surface((W, H)).convert()
            self.overlay = pygame.Surface((W, H), pygame.SRCALPHA).convert_alpha()
        else:
            self.k = 1.0
            self.screen = display
        for owner in ("kit", "renderer"):
            if hasattr(self, owner):
                getattr(self, owner).screen = self.screen
        self.menu_bg = None
        self.apply_window_size()

    def apply_window_size(self):
        """The game always renders 1280x720; the window scales it (letterboxed if dragged)."""
        if self.settings["fullscreen"] or sdl_video is None:
            return
        try:
            win = sdl_video.Window.from_display_module()
            win.size = parse_size(self.settings["window"])
            win.position = sdl_video.WINDOWPOS_CENTERED
        except (pygame.error, AttributeError, TypeError, ValueError):
            pass

    def settings_items(self):
        return settings_items(self.window_opts, self.settings_ret == "pause")

    # ----------------------------------------------------------- events / tracks
    @property
    def champ(self):
        return self.profile.get("champ")

    def save_profile(self):
        save_json(PROFILE_FILE, self.profile)

    def event(self):
        """What the setup screen and the next race are about."""
        s = self.settings
        if self.kind == "tutorial":
            return dict(track="CLASSIC", seed=1, surface="ASPHALT", bots=1, difficulty="EASY", laps=99)
        if self.kind == "attract":
            return dict(self.attract, seed=1, bots=4, difficulty="MEDIUM", laps=3)
        if self.kind == "daily":
            return daily_event()
        if self.kind == "champ":
            c = self.champ
            if c:
                r = c["rounds"][min(c["round"], len(c["rounds"]) - 1)]
                return dict(track=r["track"], seed=r["seed"], surface=r["surface"], bots=c["bots"],
                            difficulty=c["difficulty"], laps=c["laps"])
            cup = CUPS[s["cup"]]
            track, surface = cup[0] if cup else (s["track"], s["surface"])
            return dict(track=track, seed=1 if cup else s["seed"], surface=surface, bots=s["bots"],
                        difficulty=s["difficulty"], laps=s["laps"])
        ev = dict(track=s["track"], seed=s["seed"], surface=s["surface"], bots=s["bots"],
                  difficulty=s["difficulty"], laps=s["laps"])
        if self.kind == "trial":
            ev["bots"] = 0
        elif self.kind == "duo":
            ev["bots"] = s["duo_bots"]
        return ev

    def cruise_kind(self, kind=None):
        """Is this event on the endless highway (free roam, or two players free roaming)?"""
        kind = kind or self.kind
        return kind == "cruise" or (kind == "duo" and self.settings["duo_mode"] == "FREE ROAM")

    def event_settings(self):
        ev = self.event()
        return dict(self.settings, **{k: v for k, v in ev.items() if k in DEFAULTS})

    def get_track(self, name, seed):
        key = (name, seed if name == "RANDOM" else 0)
        hit = self.track_cache.get(key)
        if hit is None:
            trk = make_track(name, seed)
            hit = self.track_cache[key] = (trk, Scenery(trk))
            if len(self.track_cache) > 16:                      # forget old random seeds
                old = next(k for k in self.track_cache if k[0] == "RANDOM" and k != key)
                del self.track_cache[old]
        return hit

    def sync_track(self, now=False):
        """Load the event's track and surface (random seeds wait until scrolling stops)."""
        if self.cruise_kind() or (self.kind == "attract" and self.attract.get("highway")):
            self.pending_track = None
            s = self.cruise_settings()
            r = self.race
            if not (r is not None and r.mode == "cruise" and r.demo and r.road.kind == s["road"]
                    and self.surface == s["cruise_surface"]):
                self.start_cruise_demo()
            return
        ev = self.event()
        name, seed = ev["track"], ev["seed"]
        if not now and name == "RANDOM" and ("RANDOM", seed) not in self.track_cache:
            self.pending_track = 0.3
            return
        self.pending_track = None
        trk, scenery = self.get_track(name, seed)
        changed = trk is not self.track
        if changed:
            self.track = trk
            self.renderer.set_track(trk, scenery)
        if changed or self.surface != ev["surface"]:
            self.surface = ev["surface"]
            self.renderer.set_theme(self.surface)
            self.new_demo()
            gc.freeze()

    def cruise_settings(self):
        s = dict(self.settings)
        if self.kind == "attract" and self.attract.get("highway"):
            s.update(road=self.attract["road"], cruise_surface=self.attract["surface"], traffic="NORMAL")
        return s

    def start_cruise_demo(self):
        """Behind the menus: the highway with its traffic and a couple of cars cruising."""
        s = self.cruise_settings()
        self.race = Cruise(s, demo=True)
        self.track = self.race.road
        self.surface = s["cruise_surface"]
        self.renderer.set_track(self.race.road, self.race.scenery)
        self.renderer.set_theme(self.surface)
        self.cam.base_focal = FOCAL
        self.focus = self.race.autos[0]
        self.shot_t = 0.0
        self.cam.follow(self.focus, 0, "FAR", snap=True)

    def new_demo(self):
        if self.track.name == "HIGHWAY":
            self.start_cruise_demo()
            return
        self.cam.base_focal = FOCAL
        self.race = Race(self.track, self.event_settings(), demo=True)
        self.focus = self.race.cars[0]
        self.shot_t = 0.0
        self.cam.follow(self.focus, 0, "FAR", snap=True)

    def current_record(self):
        rec = self.records.get(record_key(self.track, self.surface))
        return rec if rec and rec.get("v") == RECORD_VERSION else None

    def record_count(self):
        return sum(1 for v in self.records.values() if isinstance(v, dict) and v.get("v") == RECORD_VERSION)

    def streak_badge(self):
        st = self.profile["streak"]
        today = datetime.date.today()
        alive = st.get("last") in (today.isoformat(), (today - datetime.timedelta(days=1)).isoformat())
        days = st.get("days", 0) if alive else 0
        return f"{days} DAY STREAK" if days >= 2 else None

    def daily_best(self):
        best = self.profile.get("daily")
        return best if best and best.get("date") == datetime.date.today().isoformat() else None

    # ----------------------------------------------------------- screens
    def go_home(self, popup=None):
        from_race = self.race is not None and not self.race.demo
        self.settings_ret = "home"
        if from_race or self.race is None:
            # the title screen's live race: a different circuit and surface each time
            self.kind = "attract"
            if random.random() < 0.22:                 # now and then: the highway
                self.attract = {"highway": True, "road": random.choice(ROAD_NAMES),
                                "surface": random.choice(list(THEMES)), "track": "HIGHWAY"}
            else:
                self.attract = {"track": random.choice(CIRCUITS), "surface": random.choice(list(THEMES))}
            self.sync_track(now=True)
        self.mode = "home"
        self.mode_t = 0.0 if popup is None else 5.0      # no intro animation behind the pop-up
        self.popup = None if popup is None else {"sel": popup, "since": 0.2}
        self.dialog = None
        self.menus.home_hl = None
        self.audio.engine_stop()
        if from_race or self.race is None:
            self.new_demo()
        if from_race:
            self.wipe()
        else:
            self.fade = 110.0

    def enter_setup(self, kind):
        from_race = self.race is not None and not self.race.demo
        self.kind = kind
        self.mode = "setup"
        self.mode_t = 0.0
        self.popup = None
        self.sel = len(self.setup_items()) - 1             # start on the START button
        self.menus.hl_y = None
        self.audio.engine_stop()
        self.sync_track(now=True)
        if from_race and not self.cruise_kind():
            self.new_demo()
        if from_race:
            self.wipe()
        else:
            self.fade = 110.0

    def enter_settings(self, ret="home"):
        self.settings_ret = ret
        self.mode = "settings"
        self.mode_t = 0.0
        self.sel = 0
        self.menus.hl_y = None
        self.fade = 110.0 if ret == "home" else 0.0

    def leave_settings(self):
        if self.settings_ret == "pause":
            self.mode = "pause"
            self.sel = PAUSE_ITEMS.index("SETTINGS")
            for h, p in enumerate(self.race.players):   # camera / split changes apply right away
                self.cams[h].follow(p, 0, self.settings["camera"], snap=True)
        else:
            self.go_home()

    def enter_hub(self):
        from_race = self.race is not None and not self.race.demo
        self.kind = "champ"
        self.mode = "hub"
        self.mode_t = 0.0
        self.popup = None
        self.sel = 0
        self.audio.engine_stop()
        self.sync_track(now=True)
        if from_race:
            self.new_demo()
        self.cal_rounds = [(self.get_track(r["track"], r["seed"])[0], r["surface"])
                           for r in self.champ["rounds"]]
        if from_race:
            self.wipe()
        else:
            self.fade = 110.0

    def enter_podium(self):
        c = self.champ
        order = champ_order(c)
        pos = next(i for i, d in enumerate(order) if d["player"]) + 1
        title = "CHAMPION" if pos == 1 else f"{ordinal(pos)} OVERALL"
        top3 = [(d["name"], d["pts"], d["player"]) for d in order[:3]]
        rest = [(d["name"], d["pts"], d["player"]) for d in order[3:]]
        self.podium_data = (title, f"{c['cup']}  ·  FINAL STANDINGS", top3, rest)
        if pos == 1:
            self.profile["stats"]["titles"] += 1
            self.award("CHAMPION", *(["GRAND_SLAM"] if all(r[0] == 1 for r in c["results"]) else []))
        bonus = G.TITLE_BONUS[pos - 1] if pos <= len(G.TITLE_BONUS) else 0
        self.profile["credits"] += bonus
        self.podium_bonus = f"+{G.fmt_cr(bonus)} SEASON BONUS" if bonus else ""
        self.profile["champ"] = None           # season over
        self.save_profile()
        self.mode = "podium"
        self.mode_t = 0.0
        self.menus._confetti = None
        self.audio.play("finish")
        self.fade = 110.0

    def enter_garage(self, ret, player=1):
        self.garage_ret = ret
        self.garage_key = "build2" if player == 2 else "build"
        self.mode = "garage"
        self.mode_t = 0.0
        self.popup = None
        self.garage_slot = 0
        self.garage_view = dict(self.profile[self.garage_key])
        self.fade = 110.0

    def leave_garage(self):
        self.save_profile()
        if self.garage_ret == "setup":
            self.mode = "setup"
            self.menus.hl_y = None
        elif self.garage_ret == "hub":
            self.mode = "hub"
        else:
            self.mode = "home"
            self.menus.home_hl = None
        self.mode_t = 5.0
        self.fade = 110.0

    def garage_preview(self):
        """Your build with the part you're looking at fitted."""
        slot = G.SLOTS[self.garage_slot]
        return dict(self.profile[self.garage_key], **{slot: self.garage_view[slot]})

    def garage_action(self, act):
        slot = G.SLOTS[self.garage_slot]
        parts = list(G.PARTS[slot])
        if act in ("up", "down"):
            self.garage_view[slot] = self.profile[self.garage_key][slot]      # stop previewing this row
            self.garage_slot = self.move(self.garage_slot, len(G.SLOTS), act)
        elif act in ("left", "right"):
            i = parts.index(self.garage_view[slot])
            self.garage_view[slot] = parts[(i + (1 if act == "right" else -1)) % len(parts)]
            self.audio.play("move")
            self.menus.kick("garage", 1 if act == "right" else -1, self.t)
        elif act in ("confirm", "pause"):
            part = self.garage_view[slot]
            prof = self.profile
            if part == prof[self.garage_key][slot]:
                self.audio.play("back")
            elif part in prof["owned"][slot]:
                self.fit_part(slot, part)
            else:
                price = G.PARTS[slot][part]["price"]
                if prof["credits"] < price:
                    self.audio.play("back")
                    self.toast = ("NOT ENOUGH CREDITS", f"{G.fmt_cr(price - prof['credits'])} SHORT", 0.0)
                else:
                    self.audio.play("select")
                    self.open_dialog(f"BUY {part}?", f"{G.fmt_cr(price)}   ·   YOU HAVE {G.fmt_cr(prof['credits'])}",
                                     ["BUY", "CANCEL"], lambda: self.buy_part(slot, part))
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.leave_garage()

    def fit_part(self, slot, part):
        build = dict(self.profile[self.garage_key], **{slot: part})
        if not G.legal(build):
            self.audio.play("back")
            over = G.weight(build) - G.WEIGHT_LIMIT
            self.toast = ("TOO HEAVY", f"{over} KG OVER THE {G.WEIGHT_LIMIT:,} KG LIMIT", 0.0)
            return False
        self.profile[self.garage_key] = build
        self.save_profile()
        self.audio.play("lap")
        return True

    def buy_part(self, slot, part):
        prof = self.profile
        prof["credits"] -= G.PARTS[slot][part]["price"]
        prof["owned"][slot] = [p for p in G.PARTS[slot] if p in prof["owned"][slot] or p == part]
        self.save_profile()
        if all(len(prof["owned"][sl]) == len(G.PARTS[sl]) for sl in G.SLOTS):
            self.award("COLLECTOR")
        if not self.fit_part(slot, part):
            self.toast = ("BOUGHT, NOT FITTED", "TOO HEAVY WITH YOUR OTHER PARTS", 0.0)

    def setup_items(self):
        items = SETUP_ITEMS.get(self.kind, SETUP_ITEMS["quick"])
        if self.kind in ("quick", "trial", "duo") and self.settings["track"] != "RANDOM":
            items = [it for it in items if it[1] != "seed"]
        if self.kind == "duo":
            roam = self.settings["duo_mode"] == "FREE ROAM"
            drop = {"track", "seed", "surface", "duo_bots", "difficulty", "laps"} if roam else \
                {"road", "traffic", "cruise_surface", "cycle"}
            items = [it for it in items if it[1] not in drop and it[0] != ("START RACE" if roam else "START DRIVING")]
        return items

    def setup_locked(self):
        return ("track", "surface", "bots", "difficulty", "laps") if self.kind == "daily" else ()

    def hub_buttons(self):
        c = self.champ
        if c["round"] >= len(c["rounds"]):
            return ["PODIUM"]
        return [f"START ROUND {c['round'] + 1}", "GARAGE", "ABANDON"]

    def rival_text(self, rows):
        """The driver nearest you in the points: your rival this season."""
        me = next(r for r in rows if r[3])
        others = [r for r in rows if not r[3]]
        if not others or not self.champ["round"]:
            return ""
        rival = min(others, key=lambda r: (abs(r[1] - me[1]), -r[1]))
        diff = rival[1] - me[1]
        gap = "LEVEL ON POINTS" if diff == 0 else (f"{diff} PTS AHEAD" if diff > 0 else f"{-diff} PTS BEHIND")
        return f"RIVAL   {rival[0]}   ·   {gap}"

    def hub_help(self):
        c = self.champ
        if c["round"] >= len(c["rounds"]):
            return ["THE FINAL STANDINGS AND THE PODIUM."]
        nxt = c["rounds"][c["round"]]
        name = self.cal_rounds[c["round"]][0].name if self.cal_rounds else nxt["track"]
        return [f"NEXT UP: {name} ON {nxt['surface']}.", "CHANGE YOUR CAR BEFORE THE NEXT ROUND.",
                "END THE SEASON NOW. ITS POINTS ARE LOST."]

    def open_dialog(self, title, sub, options, action, sel=1, on_no=None):
        self.dialog = {"title": title, "sub": sub, "options": options, "sel": sel, "since": 0.0,
                       "action": action, "no": on_no}

    # ----------------------------------------------------------- achievements
    def award(self, *ids):
        for ach_id in ids:
            title = A.unlock(self.profile, ach_id)
            if title:
                self.toast_queue.append(("ACHIEVEMENT UNLOCKED", title))
                self.audio.play("record")
        self.save_profile()

    def race_achievements(self, race, pos):
        """Checks when a race ends. pos = your (player one's) finishing position."""
        ev = self.event()
        p = race.players[0]
        got = []
        if p.finish_time is not None and ev["laps"] >= 10:
            got.append("MARATHON")
        if len(race.players) > 1:
            got.append("HEAD_TO_HEAD")
        if self.profile["stats"]["podiums"] >= 10:
            got.append("REGULAR")
        if pos == 1:
            got.append("FIRST_WIN")
            if len(race.cars) - len(race.players) >= 5:
                got.append("FROM_THE_BACK")
            if ev["difficulty"] == "HARD":
                got.append("NO_MERCY")
            if self.kind == "daily":
                got.append("DAILY_DRIVER")
            body = p.build["body"]
            got += ["HEAVYWEIGHT"] if body == "GT" else (["FEATHERWEIGHT"] if body == "SPRINT" else [])
            won = self.profile["wins_on"]
            if self.surface not in won:
                won.append(self.surface)
            if all(sf in won for sf in THEMES):
                got.append("ALL_ROUNDER")
            if self.surface == "RAIN":
                got.append("WET_WEATHER")
        raced = self.profile["raced_on"]
        if self.track.name in CIRCUITS and self.track.name not in raced:
            raced.append(self.track.name)
        if all(c in raced for c in CIRCUITS):
            got.append("TOURIST")
        self.award(*got)

    def live_achievements(self, race, dt):
        """During a race: long slides, slipstream time, places gained (player one)."""
        if race.state != "race" or not race.players:
            return
        p = race.players[0]
        st = self.ach_live
        st["slide"] = st["slide"] + dt if (p.drifting and p.speed > 12) else 0.0
        st["tow"] += dt if p.draft > 0.3 else 0.0
        if race.frame % 15 == 0 and race.race_time > 3:
            pos = race.standings().index(p) + 1
            st["gain"] = max(st["gain"], st["start"] - pos)
        if st["slide"] >= 3.0 and "SIDEWAYS" not in self.profile["ach"]:
            self.award("SIDEWAYS")
        if st["tow"] >= 10.0 and "TOW" not in self.profile["ach"]:
            self.award("TOW")
        if st["gain"] >= 5 and "CARVE_UP" not in self.profile["ach"]:
            self.award("CARVE_UP")

    def ask_quit(self):
        self.audio.play("back")
        self.open_dialog("QUIT TO DESKTOP?", "SETTINGS, RECORDS AND YOUR SEASON ARE SAVED.",
                         ["QUIT", "CANCEL"], self.quit)

    def abandon_champ(self):
        self.profile["champ"] = None
        self.save_profile()
        self.go_home(popup=MODES.index("champ"))

    def start_event(self):
        if self.kind == "champ" and not self.champ:
            s = self.settings
            self.profile["champ"] = new_championship(s["cup"], s["bots"], s["difficulty"], s["laps"])
            self.save_profile()
        self.start("trial" if self.kind == "trial" else "race")

    def start(self, mode, intro=True):
        if self.cruise_kind():
            self.start_cruise(intro)
            return
        self.sync_track(now=True)
        self.mode = "race"
        self.sel = 0
        self.popup = None
        drivers = None
        if self.kind == "champ" and self.champ:
            # bots line up in championship order (leader on pole); you start at the back
            drivers = [(d["name"], d["skill"], d["build"]) for d in champ_order(self.champ) if not d["player"]]
        elif self.kind == "daily":
            de = daily_event()
            drivers = [(name, -0.01 * k, b) for k, (name, b) in enumerate(zip(de["names"], de["builds"]))]
        elif self.kind == "tutorial":
            drivers = [("COACH", -0.36, dict(G.STARTER))]          # a slow car to follow and pass
        record = self.current_record() if mode == "trial" else None
        build = self.profile["build"]
        humans = 2 if (self.kind == "duo" and mode == "race") else 1
        builds = [build, self.profile["build2"]][:humans]
        self.race = Race(self.track, self.event_settings(), mode=mode, record=record, drivers=drivers,
                         player_builds=builds)
        self.renderer.ghost_body = build["body"]
        if not intro or self.kind == "tutorial":
            self.race.skip_intro()
        side = humans > 1 and self.settings["split"] == "SIDE BY SIDE"
        for h, p in enumerate(self.race.players):
            self.cams[h].base_focal = FOCAL * (SIDE_LENS if side else 1.0)
            self.cams[h].follow(p, 0, self.settings["camera"], snap=True)
            self.huds[h].reset()
        self.shakes = [0.0, 0.0]
        self.results_t = None
        self.points = None
        self.reward = None
        for hd in self.huds:
            hd.units = self.settings["units"]
        self.hud.intro = self.intro_text(mode)
        self.ach_live = {"slide": 0.0, "tow": 0.0, "gain": 0, "start": len(self.race.cars)}
        if self.kind == "tutorial":
            self.tut = {"step": 0, "t": 0.0, "hold": 0.0, "mark": None, "done": None}
        self.audio.engine_start([b["engine"] for b in builds])
        self.wipe()
        gc.collect()
        gc.freeze()

    def start_cruise(self, intro=True):
        """Free roam: a fresh run on a new stretch of highway."""
        s = self.settings
        builds = [self.profile["build"], self.profile["build2"]] if self.kind == "duo" else [self.profile["build"]]
        self.race = Cruise(s, builds)
        self.track = self.race.road
        self.surface = s["cruise_surface"]
        self.renderer.set_track(self.race.road, self.race.scenery)
        self.renderer.set_theme(self.surface)
        if not intro:
            self.race.skip_intro()
        self.mode = "race"
        self.sel = 0
        self.popup = None
        humans = len(builds)
        side = humans > 1 and s["split"] == "SIDE BY SIDE"
        for h, p in enumerate(self.race.players):
            self.cams[h].base_focal = FOCAL * (SIDE_LENS if side else 1.0)
            self.cams[h].follow(p, 0, s["camera"], snap=True)
            self.huds[h].reset()
            self.huds[h].units = s["units"]
        self.shakes = [0.0, 0.0]
        self.results_t = None
        self.points = None
        self.reward = None
        self.cruise_result = None
        self.banked = set()
        self.hud.intro = ("FREE ROAM", f"{s['road']}   ·   {self.surface}   ·   {s['traffic']} TRAFFIC")
        self.audio.engine_start([b["engine"] for b in builds])
        self.wipe()
        gc.collect()
        gc.freeze()

    def bank_cruise(self, p):
        """A free-roam run has ended (a crash, a restart, quitting): count its distance."""
        race = self.race
        if race is None or race.mode != "cruise" or race.demo:
            return None
        run = race.run_of(p)
        key = (id(run),)
        if key in self.banked:
            return None
        self.banked.add(key)
        c = self.profile["cruise"]
        dist = run.distance
        new_best = dist > c["best"] and dist > 200
        c["best"] = max(c["best"], dist)
        c["total"] += dist
        c["runs"] += 1
        cr = int(dist / 1000 * CRUISE_PAY / 10) * 10
        self.profile["credits"] += cr
        got = []
        if c["total"] >= 100000:
            got.append("LONG_HAUL")
        self.award(*got)
        self.save_profile()
        return dict(distance=dist, time=run.time, top=run.top, new_best=new_best, best=c["best"], credits=cr)

    def intro_text(self, mode):
        ev = self.event()
        kind = {"quick": "QUICK RACE", "trial": "TIME TRIAL", "daily": "DAILY RACE", "tutorial": "TUTORIAL",
                "duo": "2 PLAYERS",
                "champ": f"ROUND {self.champ['round'] + 1}" if self.champ else "CHAMPIONSHIP"}.get(self.kind, "")
        laps = "" if mode == "trial" or self.kind == "tutorial" else f"   ·   {ev['laps']} LAP{'S' if ev['laps'] > 1 else ''}"
        return self.track.name, f"{kind}   ·   {self.surface}{laps}"

    def on_race_finished(self):
        race = self.race
        order = race.standings()
        race.final_order = order
        pos = min(order.index(p) + 1 for p in race.players)
        st = self.profile["stats"]
        st["races"] += 1
        st["wins"] += pos == 1
        st["podiums"] += pos <= 3
        ev = self.event()
        cr = G.reward(pos, self.kind, ev["laps"], ev["bots"], ev["difficulty"])
        self.profile["credits"] += cr
        self.reward = f"+{G.fmt_cr(cr)}   ·   BALANCE {G.fmt_cr(self.profile['credits'])}"
        if self.kind == "daily":
            day = daily_event()["date"]
            best = self.daily_best()
            t = race.player.finish_time
            if not best or (pos, t) < (best["pos"], best.get("time") or 1e9):
                self.profile["daily"] = {"date": day, "pos": pos, "time": t}
            st = self.profile["streak"]
            yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
            if st.get("last") != day:
                st["days"] = st.get("days", 0) + 1 if st.get("last") == yesterday else 1
                st["last"] = day
        elif self.kind == "champ" and self.champ:
            c = self.champ
            gained = {car.name: (POINTS[i] if i < len(POINTS) else 0) for i, car in enumerate(order)}
            for d in c["drivers"]:
                d["pts"] += gained.get(d["name"], 0)
                d["wins"] += order[0].name == d["name"]
            c["last"] = gained
            c["results"].append([pos, gained[race.player.name]])
            c["round"] += 1
            self.points = gained
        self.save_profile()
        self.race_achievements(race, order.index(race.players[0]) + 1)

    def result_items(self):
        if self.race is not None and self.race.mode == "cruise":
            return ["DRIVE AGAIN", "EVENT SETUP", "MAIN MENU"]
        return {"quick": ["RACE AGAIN", "REPLAY", "EVENT SETUP", "MAIN MENU"],
                "duo": ["RACE AGAIN", "REPLAY", "EVENT SETUP", "MAIN MENU"],
                "daily": ["RETRY", "REPLAY", "MAIN MENU"],
                "champ": ["CONTINUE", "REPLAY"]}.get(self.kind, ["RACE AGAIN", "MAIN MENU"])

    def result_choice(self, choice):
        if choice == "REPLAY":
            self.enter_replay()
        elif choice in ("RACE AGAIN", "RETRY", "DRIVE AGAIN"):
            self.start("race")
        elif choice == "EVENT SETUP":
            self.enter_setup(self.kind)
        elif choice == "CONTINUE":
            self.enter_hub()
        else:
            self.go_home()

    # ----------------------------------------------------------- tutorial
    TUTORIAL = [
        ("HOLD", "throttle", "TO ACCELERATE", "REACH 100 KM/H"),
        ("PRESS", "brake", "TO BRAKE", "SLOW BELOW 60 KM/H"),
        ("STEER WITH", "steer", "THROUGH THE CORNERS", "DRIVE ON FOR 300 M"),
        ("TURN IN, HOLD", "drift", "AND COUNTER-STEER", "HOLD A SLIDE FOR A SECOND"),
        ("TUCK IN BEHIND THE CAR AHEAD", None, "", "RIDE ITS SLIPSTREAM"),
        ("NOW PULL OUT AND", None, "PASS IT", "GET AHEAD OF THE COACH"),
    ]

    def offer_tutorial(self):
        def skip():
            self.profile["tutorial"] = "skipped"
            self.save_profile()
        self.open_dialog("NEW TO GREYLINE?", "A QUICK DRIVE THROUGH THE BASICS. +500 CR WHEN YOU FINISH.",
                         ["LEARN TO DRIVE", "SKIP"], self.start_tutorial, sel=0, on_no=skip)

    def start_tutorial(self):
        self.kind = "tutorial"
        self.start("race")

    def update_tutorial(self, dt):
        tut, race = self.tut, self.race
        if race.state != "race" or tut is None:
            return
        p = race.player
        coach = next(c for c in race.cars if not c.is_player)
        if tut["done"] is not None:
            tut["done"] += dt
            if tut["done"] > 3.5:
                self.go_home(popup=0)
            return
        step = tut["step"]
        kmh = p.speed * 3.0
        tut["t"] += dt
        ok = False
        if step == 0:
            ok = kmh >= 100
        elif step == 1:
            ok = kmh < 60
        elif step == 2:
            if tut["mark"] is None:
                tut["mark"] = p.progress
            ok = p.progress - tut["mark"] >= 75
        elif step == 3:
            tut["hold"] += dt if p.drifting else 0.0             # adds up across slides
            ok = tut["hold"] >= 1.2
        elif step == 4:
            if tut["mark"] is None:
                tut["mark"] = 0.0
                if coach.progress < p.progress + 6:      # put the coach just ahead of you
                    n = self.track.n
                    i = (p.idx + 9) % n
                    coach.x, coach.z = self.track.center[i]
                    coach.a = self.track.heading[i]
                    coach.idx, coach.lat = i, 0.0
                    coach.progress = p.progress + 9
                    coach.vx, coach.vz = math.cos(coach.a) * p.speed * 0.8, math.sin(coach.a) * p.speed * 0.8
            tut["hold"] += dt if p.draft > 0.25 else 0.0         # adds up: no need to hold it in one go
            ok = tut["hold"] >= 0.8
        elif step == 5:
            ok = p.progress > coach.progress + 4
        if ok:
            tut["step"] += 1
            tut["t"], tut["hold"], tut["mark"] = 0.0, 0.0, None
            self.audio.play("lap")
            if tut["step"] >= len(self.TUTORIAL):
                tut["done"] = 0.0
                first = self.profile.get("tutorial") != "done"
                self.profile["tutorial"] = "done"
                if first:
                    self.profile["credits"] += 500
                self.save_profile()
                self.hud.banner("YOU'RE READY", "+500 CR" if first else "", 3.0, True)
                self.audio.play("record")

    # ----------------------------------------------------------- replay
    def enter_replay(self):
        race = self.race
        if getattr(race, "replay", None) is None:
            race.replay = race.recorder.build() if race.recorder else None
            race.recorder = None                  # stop recording once you're watching
        if race.replay is None:
            return
        self.mode = "replay"
        rp = race.replay
        self.replay = rp
        self.rp_t = 0.0
        self.rp_play = True
        self.rp_speed = REPLAY_SPEEDS.index(1.0)
        self.rp_cam = 0
        self.rp_ui = True
        self.rp_focus = next((i for i, c in enumerate(rp.cars) if c.human == 0), 0)
        self.rp_skids = SkidBuffer()
        self.rp_particles = Particles(QUALITY[self.settings["quality"]]["particles"])
        self.rp_wheels = {}
        self.rp_stations = tv_stations(self.track)
        self.rp_race_t, self.rp_lights = rp.pose(0.0)
        self.cam.base_focal = FOCAL
        self.cam.follow(rp.cars[self.rp_focus], 0, "CHASE", snap=True)
        self.audio.engine_start(rp.cars[self.rp_focus].build["engine"])
        self.wipe()

    def exit_replay(self):
        self.wipe()
        self.mode = "race"
        self.audio.engine_start([p.build["engine"] for p in self.race.players])
        for h, p in enumerate(self.race.players):
            self.cams[h].follow(p, 0, self.settings["camera"], snap=True)
        self.fade = 160.0

    def replay_action(self, act):
        rp = self.replay
        if act in ("confirm", "pause"):
            if not self.rp_play and self.rp_t >= rp.length - 0.05:
                self.rp_t = 0.0                   # finished: play again from the start
                self.rp_skids.clear()
            self.rp_play = not self.rp_play
            self.audio.play("move")
        elif act in ("up", "down"):
            self.rp_speed = clamp(self.rp_speed + (1 if act == "up" else -1), 0, len(REPLAY_SPEEDS) - 1)
            self.rp_play = True
            self.audio.play("move")
        elif act in ("left", "right"):
            self.rp_focus = (self.rp_focus + (1 if act == "right" else -1)) % len(rp.cars)
            self.audio.engine_start(rp.cars[self.rp_focus].build["engine"])
            self.cam.follow(rp.cars[self.rp_focus], 0, "CHASE", snap=True)
            self.audio.play("move")
        elif act == "reset":
            self.rp_cam = (self.rp_cam + 1) % len(REPLAY_CAMS)
            self.cam.base_focal = FOCAL
            self.cam.follow(rp.cars[self.rp_focus], 0, "CHASE", snap=True)
            self.audio.play("move")
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.exit_replay()

    def update_replay(self, dt):
        rp = self.replay
        speed = REPLAY_SPEEDS[self.rp_speed] if self.rp_play else 0.0
        prev = self.rp_t
        self.rp_t = clamp(self.rp_t + dt * speed, 0.0, rp.length)
        if (self.rp_t >= rp.length and speed > 0) or (self.rp_t <= 0.0 and speed < 0):
            self.rp_play = False
        if self.rp_t < prev:                      # rewinding: marks and smoke can't run backwards
            self.rp_skids.clear()
            self.rp_particles.items.clear()
            self.rp_wheels.clear()
        self.rp_race_t, self.rp_lights = rp.pose(self.rp_t)
        step = self.rp_t - prev
        smoke = self.race.surface["smoke"]
        if step > 0:
            for c in rp.cars:
                if c.drifting and c.speed > 8:
                    fx, fz = math.cos(c.a), math.sin(c.a)
                    back = 1.4 * G.spec(c.build)["length"]
                    wheels = [(c.x - fx * back + fz * s_, c.z - fz * back - fx * s_) for s_ in (-0.85, 0.85)]
                    old = self.rp_wheels.get(c.name)
                    if old:
                        for p_, q_ in zip(old, wheels):
                            self.rp_skids.append((p_, q_))
                    self.rp_wheels[c.name] = wheels
                    if random.random() < 0.35 * min(1.0, step * 60):
                        wx, wz = random.choice(wheels)
                        self.rp_particles.emit(wx, wz, fx * c.speed, fz * c.speed, smoke, 0.28, 1.0)
                else:
                    self.rp_wheels.pop(c.name, None)
            self.rp_particles.update(step)
        focus = rp.cars[self.rp_focus]
        cam = REPLAY_CAMS[self.rp_cam]
        if cam == "TV":
            tv_camera(self.cam, focus, self.rp_stations, self.track.n)
        elif cam == "ORBIT":
            self.cam.follow(focus, dt, "CHASE", yaw_offset=self.t * 0.35, look=True, dist_add=2.5)
        else:
            self.cam.follow(focus, dt, cam)
        # engine sound follows the car you're watching, at normal speed only
        if self.rp_play and REPLAY_SPEEDS[self.rp_speed] == 1.0:
            self.audio.set_state(dict(rpm=focus.rpm, load=focus.throttle_in, limiter=False, lift=9.0,
                                      slip=focus.slip, speed=focus.speed, off=focus.off_track),
                                 [], self.race.surface)
        else:
            self.audio.silence()
        self.audio.pump(dt)

    def quit_race(self):
        if self.race is not None and self.race.mode == "cruise":
            for p in self.race.players:
                self.bank_cruise(p)
        if self.kind == "tutorial":
            self.go_home()
        elif self.kind == "champ" and self.champ:
            self.enter_hub()
        else:
            self.enter_setup(self.kind)

    # ----------------------------------------------------------- input
    def change_option(self, key, opts, step):
        if key == "seed":
            if step == 0:
                self.settings["seed"] = random.randint(1, 99999)
            else:
                self.settings["seed"] = (self.settings["seed"] - 1 + step) % 99999 + 1
        else:
            cur = opts.index(self.settings[key]) if self.settings[key] in opts else 0
            self.settings[key] = opts[(cur + (step or 1)) % len(opts)]
        if key in ("track", "seed", "surface", "road", "cruise_surface", "duo_mode"):
            self.sync_track()
        elif key == "cup":
            self.sync_track(now=True)
        elif key == "quality":
            self.renderer.set_quality(self.settings["quality"])
        elif key == "vsync":
            # recreating the renderer mid-game isn't reliable on every driver: apply on restart
            self.toast = ("RESTART TO APPLY", "VSYNC " + ("ON" if self.settings["vsync"] else "OFF"), 0.0)
        elif key == "sfx":
            self.audio.set_volume(self.settings["sfx"])
        elif key == "music":
            self.audio.set_music_volume(self.settings["music"])
        elif key == "window":
            if self.settings["fullscreen"]:
                self.toast = ("WINDOW SIZE SAVED", "USED WHEN YOU LEAVE FULLSCREEN", 0.0)
            self.apply_window_size()
        elif key == "fullscreen":
            try:
                pygame.display.toggle_fullscreen()
            except pygame.error:
                try:
                    self.open_window()
                except pygame.error:
                    self.settings["fullscreen"] = not self.settings["fullscreen"]
            self.apply_window_size()
        elif key == "resolution":
            try:
                self.open_window()
            except pygame.error:            # this display can't switch live: next launch
                self.toast = ("RESTART TO APPLY", "RESOLUTION " + self.settings["resolution"], 0.0)
        save_json(SETTINGS_FILE, self.settings)
        self.audio.play("move")

    KEY_ACTIONS = {
        pygame.K_UP: "up", pygame.K_w: "up", pygame.K_DOWN: "down", pygame.K_s: "down",
        pygame.K_LEFT: "left", pygame.K_a: "left", pygame.K_RIGHT: "right", pygame.K_d: "right",
        pygame.K_RETURN: "confirm", pygame.K_KP_ENTER: "confirm", pygame.K_ESCAPE: "esc",
        pygame.K_p: "pause",
    }

    def rumble(self, low, high, ms, pad=None):
        if self.settings["vibration"]:
            self.input.rumble(low, high, ms, pad)

    def cycle_camera(self):
        cur = self.settings["camera"]
        self.settings["camera"] = CAMERA_ORDER[(CAMERA_ORDER.index(cur) + 1) % len(CAMERA_ORDER)]
        save_json(SETTINGS_FILE, self.settings)
        for h, p in enumerate(self.race.players):
            self.cams[h].follow(p, 0, self.settings["camera"], snap=True)
            self.huds[h].banner(f"{self.settings['camera']} CAM", "", 0.9, False)
        self.audio.play("move")

    def key_sets(self):
        return ["solo"] if len(self.race.players) <= 1 else ["p1", "p2"]

    def pad_for(self, human, humans):
        """Which pad drives this player: None = every pad (one player), -1 = none."""
        if humans <= 1:
            return None
        n = len(self.input.pads)
        if n >= 2:
            return human
        if n == 1:
            return 0 if human == 1 else -1        # one pad: player two takes it
        return -1

    def on_key(self, key):
        if self.mode == "controls" and self.ctl_capture:
            self.capture_key(key)
            return
        if self.mode == "replay":
            if key == pygame.K_h:
                self.rp_ui = not self.rp_ui
                return
            if key in (pygame.K_r, pygame.K_c):
                self.replay_action("reset")
                return
        if self.mode == "photo":
            if key == pygame.K_h:
                self.photo["hide"] = not self.photo["hide"]
                return
            if key == pygame.K_F12:
                self.save_photo()
                return
        if key == pygame.K_F12:
            self.screenshot()
            return
        if self.mode == "race" and self.results_t is None:
            for h, ks in enumerate(self.key_sets()):
                if self.keymap.is_reset(ks, key):
                    self.race.respawn_player(h)
                    return
                if self.keymap.is_key(ks, "camera", key):
                    self.cycle_camera()
                    return
        act = self.KEY_ACTIONS.get(key)
        if key == pygame.K_SPACE and self.mode != "race":
            act = "confirm"              # Space confirms in menus, but it's the handbrake in a race
        if act:
            self.on_action(act)

    def on_action(self, act):
        """Menu/race actions from either keyboard or controller.

        up/down/left/right, confirm (Enter, A), back (B), esc (keyboard Esc),
        pause (P, Menu button), reset (R, Y)."""
        if self.dialog:
            self.dialog_action(act)
        elif self.mode == "home":
            self.popup_action(act) if self.popup else self.home_action(act)
        elif self.mode == "setup":
            self.setup_action(act)
        elif self.mode == "settings":
            self.settings_action(act)
        elif self.mode == "controls":
            self.controls_action(act)
        elif self.mode == "hub":
            self.hub_action(act)
        elif self.mode == "garage":
            self.garage_action(act)
        elif self.mode == "achievements":
            if act in ("confirm", "back", "esc", "pause"):
                self.audio.play("back")
                self.mode = "home"
                self.mode_t = 5.0
        elif self.mode == "podium":
            if act in ("confirm", "pause", "back", "esc") and self.mode_t > 1.2:
                self.audio.play("select")
                self.go_home()
        elif self.mode == "race":
            self.race_action(act)
        elif self.mode == "pause":
            self.pause_action(act)
        elif self.mode == "photo":
            self.photo_action(act)
        elif self.mode == "replay":
            self.replay_action(act)

    # ----------------------------------------------------------- key bindings
    def apply_key_prompts(self):
        """On-screen keyboard prompts follow the one-player bindings."""
        km = self.keymap
        arrows = ("up", "down", "left", "right")

        def glyphs(action):
            return [("key", n if n in arrows else key_label(n)) for n in km.names["solo"][action]]
        self.kit.kb_override = {
            "throttle": glyphs("throttle"), "brake": glyphs("brake"),
            "steer": glyphs("left")[:1] + glyphs("right")[:1], "drift": glyphs("handbrake"),
            "reset": glyphs("reset"), "camera": glyphs("camera"), "look": glyphs("look"),
        }

        def layout(ks):
            keys = [km.names[ks][a][0] for a in ("throttle", "left", "brake", "right")]
            move = "ARROWS" if keys == ["up", "left", "down", "right"] else " ".join(key_label(n) for n in keys)
            return f"{move} + {key_label(km.names[ks]['handbrake'][0])}"
        ITEM_HELP["P1 CAR"] = f"PLAYER ONE'S BUILD.  P1: {layout('p1')}   P2: {layout('p2')}"

    def controls_action(self, act):
        if self.ctl_capture:                       # waiting for a key: B / Esc cancels
            if act in ("back", "esc"):
                self.ctl_capture = False
                self.audio.play("back")
            return
        rows = len(DRIVE_ACTIONS) + 1
        if act in ("up", "down"):
            self.ctl_sel = self.move(self.ctl_sel, rows, act)
        elif act in ("left", "right"):
            sets = ["solo", "p1", "p2"]
            self.ctl_tab = sets[(sets.index(self.ctl_tab) + (1 if act == "right" else -1)) % 3]
            self.audio.play("move")
        elif act in ("confirm", "pause"):
            if self.ctl_sel == len(DRIVE_ACTIONS):
                self.keymap.reset(self.ctl_tab)
                self.save_keys()
                self.audio.play("select")
                self.toast = ("KEYS RESET", "DEFAULT LAYOUT RESTORED", 0.0)
            else:
                self.ctl_capture = True
                self.audio.play("select")
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.mode = "settings"

    def capture_key(self, key):
        """While rebinding: the next key pressed becomes the binding (Esc cancels)."""
        self.ctl_capture = False
        if key == pygame.K_ESCAPE:
            self.audio.play("back")
            return
        name = pygame.key.name(key)
        if name in RESERVED:
            self.audio.play("back")
            self.toast = ("RESERVED KEY", "ENTER, ESC AND P ARE FOR THE MENUS", 0.0)
            return
        self.keymap.bind(self.ctl_tab, DRIVE_ACTIONS[self.ctl_sel], key)
        self.save_keys()
        self.audio.play("lap")

    def save_keys(self):
        self.settings["keys"] = self.keymap.data()
        save_json(SETTINGS_FILE, self.settings)
        self.apply_key_prompts()

    def move(self, sel, n, act, keys=("up", "down")):
        self.audio.play("move")
        return (sel + (1 if act in (keys[1], "right", "down") else -1)) % n

    def dialog_action(self, act):
        d = self.dialog
        if act in ("left", "right", "up", "down"):
            d["sel"] = self.move(d["sel"], len(d["options"]), act)
        elif act == "confirm":
            self.dialog = None
            if d["sel"] == 0:
                self.audio.play("select")
                d["action"]()
            else:
                self.audio.play("back")
                if d.get("no"):
                    d["no"]()
        elif act in ("back", "esc"):
            self.dialog = None
            self.audio.play("back")
            if d.get("no"):
                d["no"]()

    def home_action(self, act):
        if act in ("up", "down"):
            self.home_sel = self.move(self.home_sel, len(HOME_ITEMS), act)
        elif act in ("confirm", "pause"):
            label = HOME_ITEMS[self.home_sel][0]
            if label == "PLAY":
                self.audio.play("select")
                self.popup = {"sel": self.popup_sel, "since": 0.0}
            elif label == "GARAGE":
                self.audio.play("select")
                self.enter_garage("home")
            elif label == "ACHIEVEMENTS":
                self.audio.play("select")
                self.mode = "achievements"
                self.mode_t = 0.0
                self.fade = 110.0
            elif label == "SETTINGS":
                self.audio.play("select")
                self.enter_settings()
            elif label == "QUIT":
                self.ask_quit()
        elif act in ("back", "esc"):
            self.ask_quit()

    def popup_action(self, act):
        p = self.popup
        if act in ("left", "right"):
            row, col = divmod(p["sel"], 3)
            col = (col + (1 if act == "right" else -1)) % 3
            p["sel"] = row * 3 + col
            self.audio.play("move")
        elif act in ("up", "down"):
            p["sel"] = (p["sel"] + 3) % len(MODES)       # two rows of three
            self.audio.play("move")
        elif act in ("confirm", "pause"):
            self.audio.play("select")
            self.popup_sel = p["sel"]
            kind = MODES[p["sel"]]
            if kind == "champ" and self.champ:
                self.enter_hub()
            else:
                self.enter_setup(kind)
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.popup = None

    def setup_action(self, act):
        items = self.setup_items()
        locked = self.setup_locked()
        self.sel = min(self.sel, len(items) - 1)          # rows can come and go (seed, P2 car)
        if act in ("up", "down"):
            step = 1 if act == "down" else -1
            for _ in range(len(items)):
                self.sel = (self.sel + step) % len(items)
                if items[self.sel][1] not in locked or items[self.sel][1] is None:
                    break
            self.audio.play("move")
            return
        label, key, opts = items[self.sel]
        confirm = act in ("confirm", "pause")
        if key in ("car", "car2"):
            if confirm:
                self.audio.play("select")
                self.enter_garage("setup", 2 if key == "car2" else 1)
        elif key and key not in locked and (act in ("left", "right") or confirm):
            step = -1 if act == "left" else (1 if act == "right" else 0)
            self.change_option(key, opts, step)
            self.menus.kick(label, step or 1, self.t)
        elif confirm and label.startswith("START"):
            self.audio.play("select")
            self.start_event()
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.go_home(popup=MODES.index(self.kind))

    def settings_action(self, act):
        items = self.settings_items()
        if act in ("up", "down"):
            self.sel = self.move(self.sel, len(items), act)
            return
        label, key, opts = items[self.sel]
        confirm = act in ("confirm", "pause")
        if key and (act in ("left", "right") or confirm):
            step = -1 if act == "left" else (1 if act == "right" else 0)
            self.change_option(key, opts, step)
            self.menus.kick(label, step or 1, self.t)
        elif confirm:
            self.audio.play("select")
            if label == "CONTROLS":
                self.mode = "controls"
                self.ctl_sel, self.ctl_capture = 0, False
            elif label == "TUTORIAL":
                self.start_tutorial()
            elif label == "ABOUT":
                self.open_dialog(f"GREYLINE  {VERSION}", "MADE WITH PYGAME AND NUMPY  ·  EVERY SOUND IS SYNTHESIZED  ·  "
                                 "TYPE: SAIRA CONDENSED (SIL OFL)", ["CLOSE"], lambda: None, sel=0)
            elif label == "BACK":
                self.leave_settings()
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.leave_settings()

    def hub_action(self, act):
        items = self.hub_buttons()
        if act in ("left", "right", "up", "down"):
            self.sel = self.move(self.sel, len(items), act)
        elif act in ("confirm", "pause"):
            choice = items[self.sel]
            if choice.startswith("START"):
                self.audio.play("select")
                self.start("race")
            elif choice == "GARAGE":
                self.audio.play("select")
                self.enter_garage("hub")
            elif choice == "ABANDON":
                self.audio.play("back")
                self.open_dialog("ABANDON CHAMPIONSHIP?", "THIS SEASON'S POINTS WILL BE LOST.",
                                 ["ABANDON", "CANCEL"], self.abandon_champ)
            elif choice == "PODIUM":
                self.enter_podium()
        elif act in ("back", "esc"):
            self.audio.play("back")
            self.go_home(popup=MODES.index("champ"))

    def race_action(self, act):
        if self.results_t is not None and (self.race.state == "finished" or self.race.mode == "cruise"):
            hold = 0.6 if self.race.mode == "cruise" else RESULTS_DELAY + 0.6
            if self.results_t < hold:                 # don't skip the results with a stray handbrake press
                return
            items = self.result_items()
            if act in ("up", "down", "left", "right"):
                self.sel = self.move(self.sel, len(items), act)
            elif act in ("confirm", "pause"):
                self.audio.play("select")
                self.result_choice(items[self.sel])
            elif act in ("back", "esc"):
                self.result_choice(next(i for i in reversed(items) if i != "REPLAY"))
            return
        if self.race.state == "intro" and act == "confirm":
            self.race.skip_intro()
            self.audio.play("move")
            return
        if act in ("esc", "pause"):
            self.enter_pause()
        elif act == "reset":
            humans = len(self.race.players)
            if humans <= 1:
                self.race.respawn_player(0)
            else:
                for h in range(humans):
                    pad = self.pad_for(h, humans)
                    if pad is not None and pad >= 0 and self.input.pressed_on(pad, "y"):
                        self.race.respawn_player(h)

    def pause_action(self, act):
        if act in ("up", "down"):
            self.sel = self.move(self.sel, len(PAUSE_ITEMS), act)
        elif act in ("back", "esc", "pause"):
            self.mode = "race"
        elif act == "confirm":
            self.audio.play("select")
            choice = PAUSE_ITEMS[self.sel]
            if choice == "RESUME":
                self.mode = "race"
            elif choice == "SETTINGS":
                self.enter_settings("pause")
            elif choice == "PHOTO MODE":
                self.enter_photo()
            elif choice == "RESTART":
                if self.race.mode == "cruise":
                    for p in self.race.players:
                        self.bank_cruise(p)
                self.start(self.race.mode, intro=False)
            else:
                self.quit_race()

    # ----------------------------------------------------------- photo mode
    def enter_photo(self):
        race = self.race
        target = race.player or race.cars[0]
        self.mode = "photo"
        self.photo = {"car": target, "yaw": 2.6, "dist": 10.0, "height": 2.6, "hide": False, "flash": 0.0,
                      "saved": None}
        self.audio.silence()

    def photo_camera(self, scale=1):
        """The orbiting photo camera, looking at the car."""
        ph = self.photo
        car = ph["car"]
        cam = Camera()
        cam.focal = cam.base_focal = FOCAL * scale
        yaw = car.a + ph["yaw"]
        cam.x = car.x + math.cos(yaw) * ph["dist"]
        cam.z = car.z + math.sin(yaw) * ph["dist"]
        cam.y = ph["height"]
        cam.yaw = math.atan2(car.z - cam.z, car.x - cam.x)
        cam.ca, cam.sa = math.cos(cam.yaw), math.sin(cam.yaw)
        cam.set_pitch(math.atan2(ph["height"] - 0.8, ph["dist"]))
        return cam

    def update_photo(self, dt):
        ph = self.photo
        keys = pygame.key.get_pressed()
        st = self.input.state
        turn = (keys[pygame.K_RIGHT] or keys[pygame.K_d]) - (keys[pygame.K_LEFT] or keys[pygame.K_a])
        rise = (keys[pygame.K_UP] or keys[pygame.K_w]) - (keys[pygame.K_DOWN] or keys[pygame.K_s])
        zoom = (keys[pygame.K_q] or keys[pygame.K_MINUS]) - (keys[pygame.K_e] or keys[pygame.K_EQUALS])
        if abs(st.get("lx", 0.0)) > 0.2:
            turn = st["lx"]
        if abs(st.get("ly", 0.0)) > 0.2:
            rise = -st["ly"]
        zoom += st.get("lt", 0.0) - st.get("rt", 0.0)
        ph["yaw"] += turn * dt * 1.4
        ph["height"] = clamp(ph["height"] + rise * dt * 6, 0.4, 40.0)
        ph["dist"] = clamp(ph["dist"] * (1 + zoom * dt * 1.2), 4.0, 80.0)
        ph["flash"] = max(0.0, ph["flash"] - dt * 3)
        self.renderer.anim_t = self.t
        self.audio.pump(dt)

    def draw_photo(self, dt):
        rd = self.renderer
        race = self.race
        cam = self.photo_camera()
        lights = race.cars if rd.th["night"] else None
        if lights and race.mode == "cruise":
            lights = race.lights_list(cam.x, cam.z)
        rd.draw_scene(cam, race.cars, race.skids, race.particles, None,
                      race.ghost_pose if race.mode == "trial" else None, lights, race.lights())
        rd.snowfall(0, 0, 0)
        rd.post()
        k = self.kit
        ph = self.photo
        if ph["flash"] > 0:
            k.darken(0)
            self.screen.fill((int(255 * ph["flash"]),) * 3, special_flags=pygame.BLEND_RGB_ADD)
        if not ph["hide"]:
            k.slant(pygame.Rect(26, 26, 168, 30), WHITE, skew=9)
            k.text("PHOTO MODE", (110, 41), "label", BLACK, anchor="center", spacing=4)
            if ph["saved"]:
                k.text(ph["saved"], (206, 41), "tiny", (230, 230, 230), anchor="midleft", spacing=2, shadow=True)
            pad = self.kit.device == "pad"
            k.hints([("steer", "ORBIT"), ("nav", "HEIGHT"), ("zoom" if not pad else "zoompad", "ZOOM"),
                     ("confirm", f"SAVE {W * PHOTO_SCALE} x {H * PHOTO_SCALE}"), ("hide", "HIDE"),
                     ("back", "BACK")], W / 2, H - 48)

    def photo_action(self, act):
        if act == "confirm":
            self.save_photo()
        elif act == "reset":                      # Y on a pad
            self.photo["hide"] = not self.photo["hide"]
        elif act in ("back", "esc", "pause"):
            self.audio.play("back")
            self.mode = "pause"

    def save_photo(self):
        """Render the photo camera's view at 2x and save it as a PNG."""
        rd = self.renderer
        race = self.race
        k = PHOTO_SCALE
        big = pygame.Surface((W * k, H * k))
        saved_q = rd.q
        rd.q = dict(QUALITY["ULTRA"], car_near=1e9)
        rd.set_viewport(big)
        try:
            cam = self.photo_camera(k)
            lights = race.cars if rd.th["night"] else None
            if lights and race.mode == "cruise":
                lights = race.lights_list(cam.x, cam.z)
            rd.draw_scene(cam, race.cars, race.skids, race.particles, None,
                          race.ghost_pose if race.mode == "trial" else None, lights, race.lights())
            rd.photo_weather(k)
            rd.post()
        finally:
            rd.q = saved_q
            rd.set_viewport(self.screen)
            rd.free_scaled()
        try:
            self.shots_dir.mkdir(parents=True, exist_ok=True)
            name = self.shots_dir / f"greyline_photo_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
            pygame.image.save(big, str(name))
            self.photo["saved"] = f"SAVED  ·  {SHOTS_LABEL} / " + name.name.upper()
            self.photo["flash"] = 1.0
            self.audio.play("select")
        except (OSError, pygame.error):
            self.toast = ("PHOTO FAILED", "COULDN'T WRITE THE FILE", 0.0)

    def enter_pause(self):
        self.mode = "pause"
        self.sel = 0
        self.audio.silence()
        self.audio.play("back")
        # freeze a blurred copy of the current frame as the backdrop
        self.draw_world(0)
        self.kit.blur_screen(6)
        self.kit.dim(110)
        self.pause_bg = self.screen.copy()

    def controls(self):
        """One (throttle, brake, steer, handbrake) per player: their keys and their pad
        combined, the stronger input wins (then the braking assist, if it's on)."""
        k = pygame.key.get_pressed()
        humans = len(self.race.players)
        out = []
        for h, ks in enumerate(self.key_sets()):
            kb = self.keymap.drive(ks, k)
            pad = self.pad_for(h, humans)
            pd = self.input.drive(pad) if (pad is None or pad >= 0) else (0.0, 0.0, 0.0, False)
            steer = pd[2] if abs(pd[2]) > abs(kb[2]) else kb[2]
            inp = (max(kb[0], pd[0]), max(kb[1], pd[1]), steer, bool(kb[3] or pd[3]))
            if self.settings["assist"] == "BRAKING" and self.race.state == "race":
                inp = brake_assist(self.race.players[h], inp, self.race.surface)
            out.append(inp)
        return out

    def looking_back(self, h):
        """Holding look back: the player's key or LB on their pad."""
        humans = len(self.race.players)
        if self.keymap.held(self.key_sets()[h], "look", pygame.key.get_pressed()):
            return True
        pad = self.pad_for(h, humans)
        if pad is None:
            return "lb" in self.input.state["btn"]
        return pad >= 0 and pad < len(self.input.pad_states) and "lb" in self.input.pad_states[pad]["btn"]

    def screenshot(self):
        try:
            self.shots_dir.mkdir(parents=True, exist_ok=True)
            import datetime as _dt
            name = self.shots_dir / f"greyline_{_dt.datetime.now():%Y%m%d_%H%M%S}.png"
            pygame.image.save(self.display, str(name))
            self.toast = ("SCREENSHOT SAVED", f"{SHOTS_LABEL} / {name.name.upper()}", 0.0)
        except (OSError, pygame.error):
            self.toast = ("SCREENSHOT FAILED", "COULDN'T WRITE THE FILE", 0.0)

    # ----------------------------------------------------------- update
    def update(self, dt):
        self.dt = dt
        self.t += dt
        self.fade = max(0.0, self.fade - dt * 700)
        self.prev_yaw = self.cam.yaw
        if self.pending_track is not None:
            self.pending_track -= dt
            if self.pending_track <= 0:
                self.sync_track(now=True)
        if self.mode in ("settings", "controls") and self.settings_ret == "pause":
            self.mode_t += dt                     # the race stays frozen behind the pause menu
            if self.dialog:
                self.dialog["since"] += dt
            self.audio.pump(dt)
            return
        if self.mode in MENU_MODES:
            self.mode_t += dt
            if self.popup:
                self.popup["since"] += dt
            if self.dialog:
                self.dialog["since"] += dt
            self.race.update(dt, (False, False, 0, False))
            self.menu_camera(dt)
            self.renderer.anim_t = self.t
            self.audio.music(True, dt)
            return
        self.renderer.anim_t = self.t
        radio = self.race.mode == "cruise" and not self.race.demo and self.settings["radio"]
        self.audio.music(radio, dt, prefer=2 if radio else None)
        if self.mode == "pause":
            self.audio.pump(dt)
            return
        if self.mode == "photo":
            self.update_photo(dt)
            return
        if self.mode == "replay":
            self.update_replay(dt)
            return
        if self.race.mode == "cruise":
            self.update_cruise(dt)
            return

        race = self.race
        ctrl = self.controls()
        race.update(dt, ctrl)
        humans = len(race.players)
        if race.restarted:              # time trial: new run from the line
            race.restarted = False
            self.fade = 170.0
            self.shakes[0] = 0.0
            self.cam.follow(race.player, 0, self.settings["camera"], snap=True)
        for name, vol, who in race.events:
            self.audio.play(name, vol)
            for h in (range(humans) if who is None else [who]):
                if name in ("thud", "scrape"):
                    self.shakes[h] = max(self.shakes[h], vol * (1.4 if name == "thud" else 0.4))
                pad = self.pad_for(h, humans)
                if pad is not None and pad < 0:
                    continue
                # controller rumble: impacts, scrapes, and the start lights
                if name == "thud":
                    self.rumble(0.35 + 0.6 * vol, 0.25 + 0.6 * vol, 180, pad)
                elif name == "scrape":
                    self.rumble(0.15, 0.45, 90, pad)
                elif name == "red":
                    self.rumble(0.25, 0.0, 90, pad)
                elif name == "green":
                    self.rumble(0.55, 0.3, 220, pad)
        race.events.clear()
        self.pad_haptics(race)
        # continuous rumble while sliding or off the road
        if self.input.connected and race.frame % 6 == 0 and race.state != "lights":
            for h, p in enumerate(race.players):
                pad = self.pad_for(h, humans)
                if pad is not None and pad < 0:
                    continue
                slide = clamp((p.slip - 3.0) / 10.0, 0, 1) if p.drifting else 0.0
                rough = 0.3 if (p.off_track and p.speed > 8) else 0.0
                if slide or rough:
                    self.rumble(0.08 + 0.25 * slide + rough, 0.05 + 0.15 * rough, 120, pad)
        for text, sub, big, who in race.ui_events:
            for h in (range(humans) if who is None else [who]):
                self.huds[h].banner(text, sub, 0.9 if text == "GO!" else (2.2 if big else 1.6), big)
        race.ui_events.clear()
        if race.new_record:
            self.records[record_key(self.track, self.surface)] = race.new_record
            save_json(RECORDS_FILE, self.records)
            race.new_record = None
            self.profile["credits"] += G.RECORD_BONUS
            self.save_profile()
            self.toast = ("RECORD BONUS", f"+{G.fmt_cr(G.RECORD_BONUS)}", 0.0)
            circuits = {k.split("|")[0] for k, v in self.records.items()
                        if isinstance(v, dict) and v.get("v") == RECORD_VERSION}
            self.award("STOPWATCH", *(["TIME_LORD"] if all(c in circuits for c in CIRCUITS) else []))
        self.live_achievements(race, dt)
        if self.kind == "tutorial":
            self.update_tutorial(dt)
            if self.mode != "race":               # finished: already back on the title screen
                return
        if race.state == "finished" and self.results_t is None:
            self.results_t = 0.0
            self.sel = 0
            self.on_race_finished()
            order = race.standings()
            if len(race.players) > 1:
                label = "   ·   ".join(f"{p.name} {ordinal(order.index(p) + 1)}" for p in race.players)
            else:
                label = f"P{order.index(race.player) + 1} OF {len(order)}"
            self.hud.finish = (label, 0.0)
        if self.results_t is not None:
            self.results_t += dt
        motion = self.settings["motion"]
        for h, p in enumerate(race.players):
            self.shakes[h] *= math.exp(-dt * 7)
            cam = self.cams[h]
            cam.fov_kick = motion
            if race.state == "intro":
                # broadcast sweep: from the front of your car round to the chase view
                u = min(1.0, race.intro_t / INTRO_TIME)
                e = u * u * (3 - 2 * u)
                cam.follow(p, dt, "CHASE", snap=True, yaw_offset=(1 - e) * 2.7 * (1 if h == 0 else -1),
                           look=True, dist_add=(1 - e) * 5.0)
                continue
            back = self.looking_back(h)
            cam.follow(p, dt, self.settings["camera"], shake=self.shakes[h] if motion else 0.0,
                       yaw_offset=math.pi if back else 0.0, look=back, snap=back != getattr(cam, "was_back", False))
            cam.was_back = back
        humans = len(race.players)
        for h in range(humans):
            pad = self.pad_for(h, humans)
            if pad is None:
                hit = any("x" in pp for pp in self.input.pad_pressed)
            else:
                hit = pad >= 0 and self.input.pressed_on(pad, "x")
            if hit and self.results_t is None:
                self.cycle_camera()
                break
        for who, lap in race.lap_log:
            key = f"{self.track.name}|{self.surface}"
            best = self.profile["best_laps"].get(key)
            if best is None or lap < best:
                self.profile["best_laps"][key] = lap
                if best is not None:
                    self.huds[who].banner("TRACK RECORD", fmt(lap), 2.0, False)
                    self.audio.play("record")
                self.save_profile()
        race.lap_log.clear()
        for who, kind in race.launch_events:
            if kind == "perfect" and who == 0:
                self.award("LAUNCHED")
            if kind == "perfect":
                self.rumble(0.5, 0.2, 200, self.pad_for(who, humans) if humans > 1 else None)
        race.launch_events.clear()
        self.update_audio()

    def pad_haptics(self, race):
        """Gear changes, the rev limiter and the kerbs, felt through the controller."""
        if not self.input.connected or race.state not in ("race", "drive"):
            return
        humans = len(race.players)
        t = race.track
        for h, p in enumerate(race.players):
            pad = self.pad_for(h, humans)
            if pad is not None and pad < 0:
                continue
            last = self.last_gear.get(h)
            self.last_gear[h] = p.gear
            if last is not None and p.gear != last and p.speed > 3:
                if p.gear > last:
                    self.rumble(0.0, 0.4, 60, pad)        # upshift: a sharp kick
                else:
                    self.rumble(0.3, 0.1, 80, pad)        # downshift: a thump
            elif (p.rpm >= LIMITER - 60 and race.frame % 8 == 0
                  and p.build.get("engine") != "ELECTRIC"):
                self.rumble(0.0, 0.2, 60, pad)            # bouncing off the limiter
            if (race.frame % 5 == 0 and not p.off_track and p.speed > 12 and t.name != "HIGHWAY"
                    and abs(p.lat) > t.width / 2 - 1.1):
                self.rumble(0.2, 0.3, 80, pad)            # riding the kerbs

    def handle_events(self, race):
        """Sounds, shake and rumble for what happened this frame."""
        humans = len(race.players)
        for name, vol, who in race.events:
            self.audio.play(name, vol)
            for h in (range(humans) if who is None else [who]):
                if name in ("thud", "scrape", "crash"):
                    self.shakes[h] = max(self.shakes[h], vol * {"thud": 1.4, "scrape": 0.4, "crash": 2.6}[name])
                pad = self.pad_for(h, humans)
                if pad is not None and pad < 0:
                    continue
                if name == "thud":
                    self.rumble(0.35 + 0.6 * vol, 0.25 + 0.6 * vol, 180, pad)
                elif name == "crash":
                    self.rumble(1.0, 0.9, 450, pad)
                elif name == "scrape":
                    self.rumble(0.15, 0.45, 90, pad)
                elif name == "red":
                    self.rumble(0.25, 0.0, 90, pad)
                elif name == "green":
                    self.rumble(0.55, 0.3, 220, pad)
        race.events.clear()
        for text, sub, big, who in race.ui_events:
            for h in (range(humans) if who is None else [who]):
                self.huds[h].banner(text, sub, 0.9 if text == "GO!" else (2.2 if big else 1.6), big)
        race.ui_events.clear()

    def update_cruise(self, dt):
        race = self.race
        humans = len(race.players)
        scale = 1.0
        if humans == 1:                       # a crash plays out in slow motion
            run = race.run_of(race.player)
            if run.crashed is not None and run.crashed < 0.55:
                scale = 0.3
        crashed_before = {id(p) for p in race.players if race.run_of(p).crashed is not None}
        race.update(dt * scale, self.controls() if race.state == "drive" else None)
        self.renderer.set_theme_mix(*race.sky.mix())          # day, night and weather
        for p in race.players:
            run = race.run_of(p)
            if run.crashed is not None and id(p) not in crashed_before:
                res = self.bank_cruise(p)
                if humans == 1:
                    self.cruise_result = res
            if run.distance >= 10000 and "ROAD_TRIP" not in self.profile["ach"]:
                self.award("ROAD_TRIP")
        self.handle_events(race)
        self.pad_haptics(race)
        if humans == 1 and self.results_t is None:
            run = race.run_of(race.player)
            if run.crashed is not None and run.crashed > CRASH_HOLD:
                self.results_t = 0.0
                self.sel = 0
                c = self.cruise_result or {}
                self.reward = (f"+{G.fmt_cr(c.get('credits', 0))}   ·   BALANCE {G.fmt_cr(self.profile['credits'])}")
        if self.results_t is not None:
            self.results_t += dt
        motion = self.settings["motion"]
        for h, p in enumerate(race.players):
            self.shakes[h] *= math.exp(-dt * 6)
            cam = self.cams[h]
            cam.fov_kick = motion
            if race.state == "intro":
                u = min(1.0, race.intro_t / CRUISE_INTRO)
                e = u * u * (3 - 2 * u)
                cam.follow(p, dt, "CHASE", snap=True, yaw_offset=(1 - e) * 2.4 * (1 if h == 0 else -1),
                           look=True, dist_add=(1 - e) * 6.0)
                continue
            back = self.looking_back(h)
            if race.run_of(p).crashed is not None:        # hold the wreck in shot
                cam.follow(p, dt, "CHASE", yaw_offset=0.9 + race.run_of(p).crashed * 0.5, look=True,
                           dist_add=4.0, shake=self.shakes[h] if motion else 0.0)
                continue
            cam.follow(p, dt, self.settings["camera"], shake=self.shakes[h] if motion else 0.0,
                       yaw_offset=math.pi if back else 0.0, look=back, snap=back != getattr(cam, "was_back", False))
            cam.was_back = back
        if race.state == "drive":
            for h in range(humans):
                pad = self.pad_for(h, humans)
                hit = any("x" in pp for pp in self.input.pad_pressed) if pad is None else \
                    (pad >= 0 and self.input.pressed_on(pad, "x"))
                if hit and self.results_t is None:
                    self.cycle_camera()
                    break
        self.renderer.anim_t = self.t
        self.update_audio()

    def menu_camera(self, dt):
        """Behind the menus: a TV-style attract camera that cuts between cars and angles
        (the title screen) or a slow chase (blurred backdrops)."""
        cinematic = self.mode == "home"
        self.shot_t -= dt
        snap = False
        if self.shot_t <= 0 or self.focus not in self.race.cars:
            self.shot_t = random.uniform(6.0, 9.0)
            self.shot = (self.shot + 1) % len(SHOTS)
            pool = self.race.cars
            if self.race.mode == "cruise" and random.random() < 0.75:
                pool = self.race.autos              # mostly the cruising cars, now and then a truck
            self.focus = random.choice(pool)
            snap = True
            if cinematic and self.mode_t > 0.5 and not self.popup:
                self.cut = 1.0
        mode, yaw, look, extra = SHOTS[self.shot] if cinematic else SHOTS[0]
        sway = math.sin(self.t * 0.25) * (0.12 if look else 0.35)
        self.cam.follow(self.focus, dt, mode, snap=snap, yaw_offset=yaw + sway, look=look, dist_add=extra)

    def update_audio(self):
        race = self.race
        p = race.player
        pl = [dict(rpm=q.rpm, load=float(q.throttle_in), limiter=q.rpm >= LIMITER - 60,
                   lift=q.lift_t, slip=q.slip, speed=q.speed, off=q.off_track) for q in race.players]
        # the two nearest bots get their own engine voices, panned around the camera
        rx, rz = self.cam.sa, -self.cam.ca
        near = []
        for c in race.cars:
            if c.is_player:
                continue
            dx, dz = c.x - p.x, c.z - p.z
            d = math.hypot(dx, dz)
            if d < 160:
                near.append((d, c, (dx * rx + dz * rz) / (d + 4)))
        near.sort(key=lambda e: e[0])
        voices = QUALITY[self.settings["quality"]]["bot_voices"] // len(race.players)
        bots = [dict(rpm=c.rpm, load=max(0.2, float(c.throttle_in)), dist=d, pan=max(-0.9, min(0.9, pan)),
                     engine=c.build["engine"]) for d, c, pan in near[:voices]]
        self.audio.set_state(pl, bots, race.surface)
        self.audio.pump(self.dt)

    # ----------------------------------------------------------- draw
    def views(self):
        """[(camera, player car, viewport rect)] - one full-screen view, or a split screen."""
        race = self.race
        if self.mode in MENU_MODES or len(race.players) < 2:
            return [(self.cam, race.player, None)]
        if self.settings["split"] == "SIDE BY SIDE":
            rects = [pygame.Rect(0, 0, W // 2 - 2, H), pygame.Rect(W // 2 + 2, 0, W // 2 - 2, H)]
        else:
            rects = [pygame.Rect(0, 0, W, H // 2 - 2), pygame.Rect(0, H // 2 + 2, W, H // 2 - 2)]
        return [(self.cams[h], race.players[h], rects[h]) for h in range(2)]

    def draw_world(self, dt):
        rd = self.renderer
        race = self.race
        if race.mode != "cruise" and race.cars and self.frame % 20 == 0:
            rd.live_text = f"P1  {race.standings()[0].name}"      # the big screen at the stadium
        in_menu = self.mode in MENU_MODES
        views = self.views()
        base = self.display if self.hires_frame else self.screen
        k = self.k if self.hires_frame else 1.0
        if len(views) > 1:
            base.fill(BLACK)                            # the divider between the views
        lights = race.cars if rd.th["night"] else None
        if lights and race.mode == "cruise":
            lights = race.lights_list(self.cam.x, self.cam.z)
        for i, (cam, player, rect) in enumerate(views):
            if rect is not None:
                cam.base_focal = FOCAL * (SIDE_LENS if rect.w < W else 1.0)
            view = self.world_view(cam, base, rect, k)
            hidden = player if (not in_menu and self.settings["camera"] == "BUMPER") else None
            rd.draw_scene(view, race.cars, race.skids, race.particles, hidden,
                          race.ghost_pose if race.mode == "trial" else None, lights, race.lights())
            focus = self.focus if in_menu else player
            if not in_menu and self.mode != "pause" and self.settings["motion"]:
                rd.speed_lines(view, focus.speed / MAX_SPEED)
            rd.snowfall(dt if (self.mode != "pause" and i == 0) else 0, cam.yaw - self.prev_yaw,
                        focus.speed / MAX_SPEED, k)
            rd.post()
        rd.set_viewport(self.screen)

    def world_view(self, cam, base, rect, k):
        """Point the renderer at base (or a rect of it, in 1280x720 units) and return the camera
        to draw with: the same one, or a copy with its lens scaled for a bigger display."""
        rd = self.renderer
        if k == 1.0:
            rd.set_viewport(base, rect)
            return cam
        if rect is not None:
            x0, y0 = round(rect.x * k), round(rect.y * k)
            rect = pygame.Rect(x0, y0, round(rect.right * k) - x0, round(rect.bottom * k) - y0)
        rd.set_viewport(base, rect)
        c = Camera()
        c.x, c.y, c.z = cam.x, cam.y, cam.z
        c.yaw, c.ca, c.sa, c.heading = cam.yaw, cam.ca, cam.sa, cam.heading
        c.focal, c.base_focal = cam.focal * k, cam.base_focal * k
        c.set_pitch(math.atan2(cam.sp, cam.cp))
        return c

    def draw_backdrop(self, dt, dim):
        """Blurred, dimmed world behind the menu pages. It barely changes, so it's redrawn
        every third frame, at low quality (it's blurred anyway)."""
        if self.menu_bg is None or self.frame % 3 == 0 or self.menu_bg[1] != dim:
            real_q = self.renderer.q
            self.renderer.q = QUALITY["LOW"]
            try:
                self.draw_world(dt)
            finally:
                self.renderer.q = real_q
            self.kit.blur_screen(8)
            self.kit.dim(dim)
            self.menu_bg = (self.screen.copy(), dim)
        else:
            self.screen.blit(self.menu_bg[0], (0, 0))

    def mode_cards(self):
        c = self.champ
        if c:
            done = c["round"] >= len(c["rounds"])
            champ_tag = "SEASON COMPLETE" if done else f"NEXT  ·  ROUND {c['round'] + 1} OF {len(c['rounds'])}"
        else:
            champ_tag = f"5 ROUNDS  ·  {len(CUPS)} CUPS"
        n = self.record_count()
        best = self.daily_best()
        cz = self.profile["cruise"]
        return [
            dict(title="QUICK RACE", icon="flag", tag="1-5 BOTS  ·  ANY TRACK",
                 desc=["ONE RACE AGAINST THE BOTS.", "YOUR TRACK, YOUR RULES."]),
            dict(title="2 PLAYERS", icon="duo", tag="SPLIT SCREEN  ·  RACE OR ROAM",
                 desc=["RACE A FRIEND, OR CRUISE", "THE HIGHWAY TOGETHER."]),
            dict(title="FREE ROAM", icon="road",
                 tag=f"BEST RUN  ·  {cz['best'] / 1000:.1f} KM" if cz["best"] else "AN ENDLESS HIGHWAY",
                 desc=["CRUISE THROUGH THE TRAFFIC.", "CRASH AND YOU START OVER."]),
            dict(title="CHAMPIONSHIP", icon="trophy", tag=champ_tag, badge="IN PROGRESS" if c else None,
                 desc=["A FIVE-ROUND SEASON.", "25 POINTS FOR A WIN."]),
            dict(title="TIME TRIAL", icon="watch", tag=f"{n} RECORD{'S' if n != 1 else ''} SET" if n else "NO RECORDS YET",
                 desc=["SOLO STANDING-START RUNS.", "BEAT YOUR OWN GHOST."]),
            dict(title="DAILY RACE", icon="calendar", day=datetime.date.today().day,
                 badge=self.streak_badge(),
                 tag=f"TODAY'S BEST  ·  P{best['pos']}" if best else "NOT RACED TODAY",
                 desc=["ONE GRID FOR EVERYONE.", "A NEW TRACK EVERY DAY."]),
        ]

    def setup_side(self):
        if self.cruise_kind():
            cz = self.profile["cruise"]
            s = self.settings
            return {"kind": "cruise", "road": s["road"], "traffic": s["traffic"], "surface": s["cruise_surface"],
                    "best": cz["best"], "total": cz["total"], "runs": int(cz["runs"]), "units": s["units"]}
        if self.kind == "champ":
            cup = CUPS[self.settings["cup"]]
            if cup:
                rounds = [(self.get_track(t, 1)[0], sf) for t, sf in cup]
            else:
                rounds = [(None, "RANDOM SURFACE")] * 5
            return {"kind": "calendar", "cup": self.settings["cup"], "rounds": rounds}
        rec = self.current_record()
        if self.kind == "daily":
            best = self.daily_best()
            extra = ("BEST TODAY", f"P{best['pos']}" if best else "--")
        else:
            extra = ("TRIAL RECORD", fmt(rec["time"]) if rec else "--")
        title = "TODAY'S TRACK  ·  " + daily_event()["date"] if self.kind == "daily" else "TRACK"
        best = self.profile["best_laps"].get(f"{self.track.name}|{self.surface}")
        return {"kind": "track", "track": self.track, "scenery": self.renderer.scenery,
                "surface": self.surface, "extra": extra, "busy": self.pending_track is not None,
                "title": title, "best": fmt(best) if best else "--"}

    def setup_values(self):
        car = G.label(self.profile["build"])
        if self.kind == "daily":
            ev = daily_event()
            return dict(ev, track=f"RANDOM #{ev['seed']}", car=car)
        return dict(self.settings, car=car, car2=G.label(self.profile["build2"]))

    def pause_info(self):
        race = self.race
        info = f"{self.track.name}  /  {self.surface}"
        if race.mode == "cruise":
            km = "  ".join(f"{p.name} {race.run_of(p).distance / 1000:.1f} KM" for p in race.players)
            return f"FREE ROAM  /  {race.road.kind}  /  {self.surface}  /  {km}"
        if race.mode == "trial":
            info += f"  /  TIME TRIAL  RUN {race.run}"
        elif len(race.players) > 1:
            order = race.standings()
            info += "  /  " + "  ".join(f"{p.name} {ordinal(order.index(p) + 1)}" for p in race.players)
        else:
            pos = race.standings().index(race.player) + 1
            info += f"  /  P{pos}  LAP {min(race.player.laps_done + 1, race.laps)}/{race.laps}"
        if self.kind == "champ" and self.champ:
            info = f"ROUND {self.champ['round'] + 1}  /  " + info
        if self.kind == "tutorial":
            info = "TUTORIAL"
        return info

    def draw(self, dt):
        """Draw the frame. At a higher RESOLUTION the world goes straight onto the display while
        you drive and the HUD onto a clear 1280x720 layer that's scaled over it; everything
        else is drawn at 1280x720 and scaled up as a whole."""
        if self.k == 1.0:
            self._draw(dt)
            return
        self.hires_frame = (self.mode == "race" and self.results_t is None) or self.mode == "replay"
        if not self.hires_frame:
            self._draw(dt)
            pygame.transform.smoothscale(self.screen, self.display.get_size(), self.display)
            return
        canvas = self.screen
        self.overlay.fill((0, 0, 0, 0))
        self.screen = self.kit.screen = self.overlay
        self.renderer.screen = self.overlay
        try:
            self._draw(dt)
        finally:
            self.screen = self.kit.screen = canvas
            self.renderer.set_viewport(canvas)
            self.hires_frame = False
        self.composite_overlay()

    def composite_overlay(self):
        """Scale the HUD layer up onto the display, but only the strips that have something on."""
        ov = self.overlay
        T = 80
        a = pygame.surfarray.pixels_alpha(ov)
        rows = (a.reshape(W // T, T, H // T, T).max(axis=(1, 3)) > 0).T.tolist()
        del a
        k = self.k
        disp = self.display
        for row, cols in enumerate(rows):
            c = 0
            n = len(cols)
            while c < n:
                if not cols[c]:
                    c += 1
                    continue
                c0 = c
                while c < n and cols[c]:
                    c += 1
                r = pygame.Rect(c0 * T, row * T, (c - c0) * T, T)
                x0, y0 = round(r.x * k), round(r.y * k)
                size = (round(r.right * k) - x0, round(r.bottom * k) - y0)
                disp.blit(pygame.transform.smoothscale(ov.subsurface(r), size), (x0, y0))

    def _draw(self, dt):
        k = self.kit
        m = self.mode
        self.menus.hints_on = not (self.popup or self.dialog)
        if m == "replay":
            rp = self.replay
            rd = self.renderer
            focus = rp.cars[self.rp_focus]
            cam_name = REPLAY_CAMS[self.rp_cam]
            hidden = focus if cam_name == "BUMPER" else None
            view = self.world_view(self.cam, self.display if self.hires_frame else self.screen, None,
                                   self.k if self.hires_frame else 1.0)
            rd.draw_scene(view, rp.cars, self.rp_skids, self.rp_particles, hidden, None,
                          rp.cars if rd.th["night"] else None, self.rp_lights)
            playing = self.rp_play and REPLAY_SPEEDS[self.rp_speed] > 0
            rd.snowfall(dt * REPLAY_SPEEDS[self.rp_speed] if playing else 0.0, self.cam.yaw - self.prev_yaw,
                        focus.speed / MAX_SPEED, self.k if self.hires_frame else 1.0)
            rd.post()
            rd.set_viewport(self.screen)
            if self.rp_ui:
                order = rp.standings(self.rp_race_t)
                self.menus.replay_hud(order, focus, cam_name, self.rp_t, rp.length,
                                      REPLAY_SPEEDS[self.rp_speed], self.rp_play, self.t)
        elif m == "pause":
            self.screen.blit(self.pause_bg, (0, 0))
            items = [("END DRIVE" if it == "QUIT RACE" and self.race.mode == "cruise" else it) for it in PAUSE_ITEMS]
            self.menus.pause(items, self.sel, self.race, self.pause_info(), self.t, dt)
        elif m == "photo":
            self.draw_photo(dt)
        elif m == "home":
            self.draw_world(dt)
            if self.cut > 0:
                k.darken(230 * self.cut)
                self.cut = max(0.0, self.cut - dt * 4)
            stats = self.profile["stats"]
            career = [("CREDITS", G.short_num(self.profile["credits"])), ("RACES", stats["races"]),
                      ("PODIUMS", stats["podiums"]), ("WINS", stats["wins"]), ("TITLES", stats["titles"])]
            got, total = A.count(self.profile)
            items = [(lab, f"{got} / {total}" if lab == "ACHIEVEMENTS" else sub, lock)
                     for lab, sub, lock in HOME_ITEMS]
            self.menus.home(items, self.home_sel, career, (self.track.name, self.surface), self.t, dt,
                            self.mode_t, self.pad_name())
            k.text(f"V{VERSION}", (W - 26, H - 26), "tiny", (90, 90, 90), anchor="bottomright", spacing=2)
            if self.popup:
                self.menus.play_popup(self.mode_cards(), self.popup["sel"], self.popup["since"], dt)
        elif m == "garage":
            prof = self.profile
            self.menus.garage(prof[self.garage_key], self.garage_view, self.garage_slot, self.garage_preview(),
                              prof["owned"], prof["credits"], self.t, dt,
                              lambda build, center: self.renderer.draw_showcase(build, self.t * 0.45, center),
                              "PLAYER 2" if self.garage_key == "build2" else "MENU")
        elif m in MENU_MODES:
            if m in ("settings", "controls") and self.settings_ret == "pause":
                self.screen.blit(self.pause_bg, (0, 0))
            else:
                self.draw_backdrop(dt, {"controls": 80, "podium": 100, "hub": 130, "achievements": 140}.get(m, 120))
            if m == "setup":
                self.menus.setup("PLAY", SETUP_TITLES.get(self.kind, "PLAY"), self.setup_items(), self.sel,
                                 self.setup_values(), self.setup_locked(), self.setup_side(), self.t, dt)
            elif m == "settings":
                self.menus.settings(self.settings_items(), self.sel, self.settings, self.t, dt, SETTINGS_GAPS,
                                    "PAUSED" if self.settings_ret == "pause" else "MENU")
            elif m == "controls":
                self.menus.controls(self.keymap, self.ctl_tab, self.ctl_sel, self.ctl_capture, self.pad_name(),
                                    self.t)
            elif m == "hub":
                c = self.champ
                done, total = c["round"], len(c["rounds"])
                if done >= total:
                    label = "FINAL STANDINGS"
                elif done:
                    label = f"STANDINGS AFTER ROUND {done} OF {total}"
                else:
                    label = f"ROUND 1 OF {total}  ·  SEASON START"
                rows = [(d["name"], d["pts"], d["wins"], d["player"]) for d in champ_order(c)]
                side = {"title": "SEASON COMPLETE" if done >= total else f"ROUND {done + 1} OF {total}",
                        "rounds": self.cal_rounds, "results": c["results"],
                        "current": done if done < total else -1, "help": self.hub_help()}
                self.menus.hub(c["cup"], label, rows, c["last"] if done else None, self.hub_buttons(),
                               self.sel, side, self.mode_t, self.t, dt, self.rival_text(rows))
            elif m == "garage":
                pass
            elif m == "achievements":
                self.menus.achievements(A.ACHIEVEMENTS, self.profile["ach"], self.mode_t)
            elif m == "podium":
                title, sub, top3, rest = self.podium_data
                self.menus.podium(title, sub, top3, rest, self.mode_t, dt, self.podium_bonus)
        elif self.race.mode == "cruise":
            self.draw_world(dt)
            self.draw_cruise_overlay(dt)
        else:
            self.draw_world(dt)
            race = self.race
            if self.results_t is not None and self.results_t < RESULTS_DELAY:
                self.hud.draw(race, self.settings["minimap"], dt, clean=True) if len(race.players) == 1 \
                    else self.hud.finish_card(dt)
            elif self.results_t is not None:
                k.blur_screen(6)
                k.dim(150)
                sub = None
                if self.kind == "champ" and self.champ:
                    c = self.champ
                    sub = f"{c['cup']}  ·  ROUND {c['round']} OF {len(c['rounds'])}"
                elif self.kind == "daily":
                    sub = "DAILY RACE  ·  " + daily_event()["date"]
                order = race.final_order if self.kind == "champ" else None
                title = None
                if len(race.players) > 1:
                    now_order = race.standings()
                    pos = [now_order.index(p) + 1 for p in race.players]
                    title = "P1 WINS" if pos[0] < pos[1] else "P2 WINS"
                    sub = f"P1 {ordinal(pos[0])}   ·   P2 {ordinal(pos[1])}"
                self.menus.results(race, self.sel, self.result_items(), self.results_t, ordinal,
                                   self.points, sub, order, self.reward, title)
            elif race.state == "intro":
                self.menus.race_intro(self.hud.intro, race.intro_t, INTRO_TIME)
            elif len(race.players) > 1:
                for h, (cam, player, rect) in enumerate(self.views()):
                    real = k.screen
                    k.screen = self.screen.subsurface(rect)
                    try:
                        self.huds[h].draw_split(race, player, rect.size, dt)
                    finally:
                        k.screen = real
                lights = race.lights()
                if lights:
                    side = self.settings["split"] == "SIDE BY SIDE"
                    self.hud.start_lights(*lights, race.lights_t, top=20 if side else H // 2 - 37)
                if self.settings["minimap"]:
                    self.hud.minimap(race)
            else:
                self.hud.draw(race, self.settings["minimap"], dt, clean=self.settings["hud"] == "CLEAN")
                if self.kind == "tutorial" and self.tut and self.tut["done"] is None and race.state == "race":
                    before, action, after, goal = self.TUTORIAL[self.tut["step"]]
                    if self.settings["units"] == "MPH":
                        goal = goal.replace("100 KM/H", "60 MPH").replace("60 KM/H", "35 MPH")
                    self.menus.tutorial_card(self.tut["step"], len(self.TUTORIAL), before, action, after, goal)
        if self.dialog:
            d = self.dialog
            self.menus.dialog(d["title"], d["sub"], d["options"], d["sel"], d["since"])
        if self.settings["fps"]:
            k.text(f"{self.clock.get_fps():.0f} FPS", (W - 26, H - 270) if m == "race" else (W - 26, 12),
                   "tiny", (150, 150, 150), anchor="topright", spacing=2, shadow=True)
        if self.toast is None and self.toast_queue:
            self.toast = (*self.toast_queue.pop(0), 0.0)
        if self.toast:
            title, sub, age = self.toast
            age += dt
            self.toast = (title, sub, age) if age < 3.0 else None
            self.menus.toast(title, sub, age)
        if self.fade > 0:
            k.darken(self.fade)
        if self.wipe_t is not None:
            self.draw_wipe(dt)

    def draw_cruise_overlay(self, dt):
        race = self.race
        k = self.kit
        if self.results_t is not None:
            k.blur_screen(6)
            k.dim(150)
            self.menus.cruise_results(self.cruise_result or {}, self.sel, self.result_items(), self.results_t,
                                      self.reward, self.settings["units"])
        elif race.state == "intro":
            self.menus.race_intro(self.hud.intro, race.intro_t, CRUISE_INTRO)
        elif len(race.players) > 1:
            for h, (cam, player, rect) in enumerate(self.views()):
                real = k.screen
                k.screen = self.screen.subsurface(rect)
                try:
                    self.huds[h].draw_cruise_split(race, player, rect.size, dt)
                finally:
                    k.screen = real
        else:
            self.hud.draw_cruise(race, race.player, dt, clean=self.settings["hud"] == "CLEAN",
                                 best=self.profile["cruise"]["best"])

    def wipe(self):
        """Slanted broadcast wipe: a black slab with a white edge sweeps off the new screen."""
        self.wipe_t = 0.0
        self.fade = 0.0

    def draw_wipe(self, dt):
        self.wipe_t += dt
        u = self.wipe_t / 0.42
        if u >= 1.0:
            self.wipe_t = None
            return
        e = u * u * (3 - 2 * u)
        sk = 260
        x = -sk + (W + 2 * sk) * e                  # leading edge moves left to right
        pygame.draw.polygon(self.screen, BLACK, [(x + sk, 0), (W + sk, 0), (W + sk, H), (x, H)])
        pygame.draw.polygon(self.screen, (235, 235, 235), [(x + sk - 14, 0), (x + sk, 0), (x, H), (x - 14, H)])

    def pad_name(self):
        return self.input.pads[0].name.upper() if self.input.pads else None

    # ----------------------------------------------------------- loop
    def quit(self):
        save_json(SETTINGS_FILE, self.settings)
        self.save_profile()
        pygame.quit()
        sys.exit()

    def run(self):
        while True:
            cap = self.settings["fps_cap"]
            dt = min(self.clock.tick(0 if cap == "OFF" else cap) / 1000.0, 1 / 30)
            self.frame += 1
            for e in pygame.event.get():
                self.input.on_event(e)
                if e.type == pygame.QUIT:
                    self.quit()
                elif e.type == pygame.KEYDOWN:
                    self.on_key(e.key)
            for act in self.input.poll(dt):
                self.on_action(act)
            for title, sub in self.input.messages:
                self.toast = (title, sub, 0.0)
                self.audio.play("select")
            self.input.messages.clear()
            self.kit.device = self.input.device
            self.kit.family = self.input.family
            self.update(dt)
            self.draw(dt)
            pygame.display.flip()


def main():
    for hint in ("SDL_JOYSTICK_HIDAPI_PS4_RUMBLE", "SDL_JOYSTICK_HIDAPI_PS5_RUMBLE"):
        os.environ.setdefault(hint, "1")              # rumble on PlayStation pads too
    pygame.mixer.pre_init(SAMPLE_RATE, -16, 2, 512)
    pygame.init()
    try:
        App().run()
    except Exception:
        try:                                          # the built game has no console: keep a note
            (DATA / "crash.log").write_text(f"GREYLINE {VERSION}\n\n" + traceback.format_exc())
        except OSError:
            pass
        raise


if __name__ == "__main__":
    main()
