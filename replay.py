"""Race replays: every car recorded 30 times a second, played back with TV-style cameras.

Recording is a list of compact tuples (cheap to append during the race). When the replay is
opened it becomes numpy arrays, and any moment can be rebuilt by interpolating between the
two nearest samples, so the replay can be paused, slowed down, fast-forwarded and rewound.
"""
import bisect
import math

import numpy as np

from config import FOCAL, clamp, wrap_angle

RATE = 30.0                  # samples per second
TAIL = 12.0                  # keep recording this long after the race is decided
FIELDS = ("x", "z", "a", "roll", "pitch", "speed", "rpm", "throttle_in", "slip", "gear",
          "progress", "braking", "drifting", "off_track", "reversing")
ANGLE = FIELDS.index("a")
FLAGS = FIELDS.index("braking")      # this field and the ones after it are on/off
CAMERAS = ("TV", "CHASE", "HELI", "BUMPER", "ORBIT")
SPEEDS = (-4.0, -1.0, 0.25, 0.5, 1.0, 2.0, 4.0)


class Recorder:
    def __init__(self, race):
        self.cars = [(c.name, dict(c.build), c.is_player, c.human, c.finish_time) for c in race.cars]
        self.samples = []            # (clock, race_time, lights, [per-car tuple])
        self.clock = 0.0
        self.next_t = 0.0
        self.done_at = None

    def record(self, race, dt):
        if self.done_at is not None and self.clock - self.done_at > TAIL:
            return
        self.clock += dt
        if race.state == "finished" and self.done_at is None:
            self.done_at = self.clock
        if self.clock < self.next_t:
            return
        self.next_t = self.clock + 1.0 / RATE
        self.samples.append((self.clock, race.race_time, race.lights(),
                             [(c.x, c.z, c.a, c.roll, c.pitch, c.speed, c.rpm, float(c.throttle_in),
                               c.slip, c.gear, c.progress, c.braking, c.drifting, c.off_track,
                               c.reversing) for c in race.cars]))
        self.finish_times = [c.finish_time for c in race.cars]

    def build(self):
        return Replay(self) if len(self.samples) > 2 else None


class ReplayCar:
    """Stand-in for a Car that the renderer and HUD can draw."""

    def __init__(self, name, build, is_player, human, finish_time):
        self.name, self.build, self.is_player, self.human = name, build, is_player, human
        self.finish_time = finish_time
        self.lap_times = []
        for f in FIELDS:
            setattr(self, f, 0.0)
        self.lift_t = 9.0


class Replay:
    def __init__(self, rec):
        self.t = np.array([s[0] for s in rec.samples])
        self.race_t = np.array([s[1] for s in rec.samples])
        self.lights = [s[2] for s in rec.samples]
        self.data = np.array([s[3] for s in rec.samples], dtype=float)     # (n, cars, fields)
        self.cars = [ReplayCar(n, b, p, h, ft) for (n, b, p, h, _), ft in zip(rec.cars, rec.finish_times)]
        self.length = float(self.t[-1])
        self.times = self.t.tolist()

    def pose(self, t):
        """Move every ReplayCar to replay time t; returns (race_time, lights)."""
        t = clamp(t, 0.0, self.length)
        i = bisect.bisect_right(self.times, t)
        i = min(max(i, 1), len(self.times) - 1)
        t0, t1 = self.times[i - 1], self.times[i]
        u = clamp((t - t0) / max(1e-6, t1 - t0), 0.0, 1.0)
        a, b = self.data[i - 1], self.data[i]
        mix = a + (b - a) * u
        near = a if u < 0.5 else b
        for k, car in enumerate(self.cars):
            row = mix[k]
            for f, name in enumerate(FIELDS):
                if f == ANGLE:
                    v = a[k, f] + wrap_angle(b[k, f] - a[k, f]) * u
                elif f >= FLAGS:
                    v = bool(near[k, f])
                else:
                    v = row[f]
                setattr(car, name, v)
            car.gear = int(round(car.gear))
        rt = self.race_t[i - 1] + (self.race_t[i] - self.race_t[i - 1]) * u
        return rt, (self.lights[i - 1] if u < 0.5 else self.lights[i])

    def standings(self, race_time):
        def key(c):
            if c.finish_time is not None and c.finish_time <= race_time:
                return (0, c.finish_time)
            return (1, -c.progress)
        return sorted(self.cars, key=key)


# ---------------------------------------------------------------- cameras
def tv_stations(track):
    """Trackside camera positions: every ~90 m, on the outside of the bends."""
    out = []
    step = 22
    flip = 1
    for k, i in enumerate(range(0, track.n, step)):
        turn = track.turn_ahead((i - 6) % track.n, 12)
        side = (1 if turn > 0 else -1) if abs(turn) > 0.12 else flip
        flip = -flip
        c, r = track.center[i], track.right[i]
        off = track.width / 2 + 15
        out.append((i, c[0] + r[0] * off * side, c[1] + r[1] * off * side, 4.5 + 2.5 * (k % 2)))
    return out


def tv_camera(cam, car, stations, n):
    """Point the camera from the trackside station the car is approaching (or just passed),
    zooming so the car stays a steady size, like a broadcast."""
    idx = int(car.progress) % n
    best = None
    for st in stations:
        d = (st[0] - idx) % n
        if d > n - 7:            # just went past it: hold this shot a moment longer
            d -= n
        if best is None or d < best[0]:
            best = (d, st)
    _, (_, sx, sz, sy) = best
    dx, dz = car.x - sx, car.z - sz
    dist = math.hypot(dx, dz)
    cam.x, cam.y, cam.z = sx, sy, sz
    cam.yaw = math.atan2(dz, dx)
    cam.ca, cam.sa = math.cos(cam.yaw), math.sin(cam.yaw)
    cam.focal = clamp(FOCAL * dist / 17.0, FOCAL * 0.9, FOCAL * 5.0)
    cam.set_pitch(math.atan2(sy - 0.8, max(dist, 1.0)))
