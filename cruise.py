"""Free roam: cruise the endless highway through the traffic. Hit anything and the run is over;
the distance you covered is what counts.

A Cruise looks enough like a Race (cars, players, skids, particles, lights...) for the app to
draw it with the same renderer, cameras and split screen.
"""
import math
import random

import garage as G
from car import Car, GEAR_TOP, REDLINE, collide
from config import QUALITY, SEG_LEN, THEMES, blend_theme, clamp, wrap_angle
from highway import BIOME_NAMES, Highway, Traffic
from render import Particles, SkidBuffer

INTRO_TIME = 2.6            # the camera swings round while you roll along
ROLLING = 24.0              # units/s at the start (72 km/h on the dial)
CRASH_HOLD = 2.0            # seconds after a crash before the run ends (or you respawn in 2P)
MILESTONE = 5000.0          # a banner every 5 km


CYCLE_SPEEDS = {"OFF": 0.0, "SLOW": 0.5, "NORMAL": 1.0, "FAST": 2.0}
HOLD = {"DAY": 110.0, "ASPHALT": 55.0, "NIGHT": 110.0, "RAIN": 70.0, "SNOW": 65.0, "DIRT": 40.0}
BLEND = 24.0                # seconds for one condition to turn into the next (at NORMAL)
NOTES = {"RAIN": ("RAIN", "THE ROAD'S GETTING WET"), "SNOW": ("SNOW", "GRIP IS DOWN. EASY ON THE THROTTLE"),
         "NIGHT": ("NIGHTFALL", "LIGHTS ON"), "DAY": ("CLEAR SKIES", ""), "DUSK": ("SUNSET", ""),
         "DAWN": ("SUNRISE", "")}


class Sky:
    """Free roam's day and weather: hold a surface for a while, then blend into the next.
    Day turns to sunset, night, dawn and day again; rain or snow can sweep in during the day."""

    def __init__(self, start, speed, seed):
        self.speed = speed
        self.rnd = random.Random(seed * 3 + 7)
        self.cur = start
        self.nxt = None
        self.t = self.rnd.uniform(0.2, 0.6) * HOLD.get(start, 60.0)     # part way into the first spell
        self.dusk = start != "NIGHT"            # ASPHALT is sunset on the way to night, else dawn

    def _next(self):
        c = self.cur
        if c == "DAY":
            r = self.rnd.random()
            if r < 0.3:
                return "RAIN"
            if r < 0.42:
                return "SNOW"
            self.dusk = True
            return "ASPHALT"
        if c == "ASPHALT":
            return "NIGHT" if self.dusk else "DAY"
        if c == "NIGHT":
            self.dusk = False
            return "ASPHALT"
        return "DAY"                            # after rain, snow (or gravel): clear skies

    def update(self, dt):
        """Advance; returns a (title, sub) notice when a change starts, else None."""
        if not self.speed:
            return None
        self.t += dt * self.speed
        if self.nxt is None:
            if self.t >= HOLD.get(self.cur, 60.0):
                self.nxt = self._next()
                self.t = 0.0
                key = self.nxt if self.nxt != "ASPHALT" else ("DUSK" if self.dusk else "DAWN")
                if self.cur in ("RAIN", "SNOW") and self.nxt == "DAY":
                    key = "DAY"
                return NOTES.get(key)
        elif self.t >= BLEND:
            self.cur, self.nxt = self.nxt, None
            self.t = 0.0
        return None

    def mix(self):
        """(from surface, to surface, 0..1)."""
        if self.nxt is None:
            return self.cur, self.cur, 0.0
        u = clamp(self.t / BLEND, 0.0, 1.0)
        return self.cur, self.nxt, u * u * (3 - 2 * u)


class Run:
    """One player's current run."""

    def __init__(self, start):
        self.start = start          # absolute sample where this run began
        self.crashed = None         # seconds since the crash
        self.top = 0.0
        self.time = 0.0
        self.biome = None
        self.next_mark = MILESTONE
        self.region_t = None        # seconds since the region card appeared
        self.distance = 0.0


class Cruise:
    mode = "cruise"
    laps = 0

    def __init__(self, settings, builds=None, demo=False, seed=None):
        self.demo = demo
        self.seed = seed or random.randint(1, 99999)
        self.road = Highway(settings.get("road", "MOTORWAY"), self.seed)
        self.track = self.road
        self.scenery = self.road.scenery
        start = settings.get("cruise_surface", settings.get("surface", "ASPHALT"))
        self.surface = THEMES[start]
        self.sky = Sky(start, 0.0 if demo else CYCLE_SPEEDS.get(settings.get("cycle", "NORMAL"), 1.0),
                       self.seed)
        self._sky_step = None
        self.traffic = Traffic(self.road, settings.get("traffic", "NORMAL"), self.seed)
        self.skids = SkidBuffer(900)
        self.particles = Particles(QUALITY[settings.get("quality", "HIGH")]["particles"])
        self.events = []            # (sound, volume, player index or None)
        self.ui_events = []         # (text, sub, big, player index or None)
        self.frame = 0
        self.time = 0.0
        self.state = "drive" if demo else "intro"
        self.intro_t = 0.0
        self.ghost_pose = None
        self.recorder = None
        self.restarted = False
        start = 60
        lanes = self.road.lanes_fwd
        self.players, self.autos = [], []
        if demo:
            for k in range(2):
                lane = lanes[k % len(lanes)]
                c = Car(self.road, start + 9 * k, lane, "PACE", build=G.random_build())
                c.ap_speed = random.uniform(40, 48)
                self._roll(c, start + 9 * k, ROLLING + 10)
                self.autos.append(c)
        else:
            builds = builds or [dict(G.STARTER)]
            for h, b in enumerate(builds):
                lane = lanes[min(len(lanes) - 1, 1 + h)] if len(lanes) > 1 else lanes[0]
                name = "YOU" if len(builds) == 1 else f"P{h + 1}"
                p = Car(self.road, start - 4 * h, lane, name, is_player=True, build=b)
                p.human = h
                self._roll(p, start - 4 * h, ROLLING)
                self.players.append(p)
        self.player = self.players[0] if self.players else None
        self.runs = {id(p): Run(p.progress) for p in self.players + self.autos}
        self.traffic.populate(start, self.players + self.autos)
        self.road.extend(start)

    # ------------------------------------------------------------ race-like interface
    @property
    def cars(self):
        return self.players + self.autos + self.traffic.vehicles

    def lights(self):
        return None

    def standings(self):
        return list(self.players)

    def lights_list(self, cam_x, cam_z):
        """Who gets headlight beams at night: the players and the nearest few others."""
        others = sorted((c for c in self.autos + self.traffic.vehicles),
                        key=lambda c: (c.x - cam_x) ** 2 + (c.z - cam_z) ** 2)[:4]
        return self.players + others

    def run_of(self, p):
        return self.runs[id(p)]

    def skip_intro(self):
        if self.state == "intro":
            self.state = "drive"

    def banner(self, text, sub="", big=True, who=None):
        self.ui_events.append((text, sub, big, who))

    @staticmethod
    def _roll(c, a, v):
        c.progress = float(a)
        c.vx, c.vz = math.cos(c.a) * v, math.sin(c.a) * v
        c.gear = next((g for g, top in enumerate(GEAR_TOP) if v < top * 0.92), len(GEAR_TOP) - 1)
        c.rpm = v / GEAR_TOP[c.gear] * REDLINE

    def respawn_player(self, who=0):
        """R / Y: back into a lane, pointing the right way (it doesn't end the run)."""
        if who < len(self.players):
            p = self.players[who]
            if self.run_of(p).crashed is None:
                self._place_in_lane(p, p.progress, max(8.0, min(p.speed, 20.0)))

    def _place_in_lane(self, p, a, v):
        road = self.road
        lanes = road.lanes_fwd
        best = None
        for lat in lanes:
            near = min((abs(veh.s - a) for veh in self.traffic.vehicles
                        if veh.dir > 0 and abs(veh.lat - lat) < 3.0), default=99)
            if best is None or near > best[0]:
                best = (near, lat)
        x, z, h = road.point(a, best[1])
        i = int(a) % road.n
        p.x, p.z, p.a = x, z, h
        p.idx, p.lat = road.nearest(x, z, i)
        p.progress = float(road.abs_of(p.idx, int(a)))
        p.steer = 0.0
        p.drifting = False
        p.prev_wheels = None
        self._roll(p, p.progress, v)

    # ------------------------------------------------------------ update
    def update(self, dt, controls=None):
        self.frame += 1
        if controls is not None and not isinstance(controls, list):
            controls = [controls]
        movers = self.players + self.autos
        lead = max(c.progress for c in movers)
        lo = min(c.progress for c in movers)
        self.road.extend(int(lead))
        if self.state == "intro":
            self.intro_t += dt
            if self.intro_t >= INTRO_TIME:
                self.state = "drive"
        else:
            self.time += dt
            note = self.sky.update(dt)
            if note:
                self.banner(note[0], note[1], False)
            a, b, u = self.sky.mix()
            step = (a, b, int(round(u * 16)))
            if step != self._sky_step:             # grip and spray follow the weather
                self._sky_step = step
                self.surface = blend_theme(THEMES[a], THEMES[b], step[2] / 16) if a != b else THEMES[a]
        self.traffic.update(dt, movers, lo, lead)
        for kind, veh in self.traffic.events:
            if kind == "horn":
                self.events.append(("horn" if veh.kind not in ("TRUCK", "BUS") else "horn_big", 1.0, None))
            else:
                self.events.append(("whoosh", 1.0, None))
        surf = self.surface
        for c in movers:
            run = self.run_of(c)
            if run.crashed is not None:
                run.crashed += dt
                inputs = (0.0, 0.35, 0.0, False)
            elif not c.is_player or self.state == "intro" or controls is None:
                inputs = self.autopilot(c, dt, ROLLING if self.state == "intro" and c.is_player else None)
            else:
                inputs = controls[c.human]
            c.update(dt, *inputs, self.time, self.skids, 10 ** 9, surf)
            self._median(c)
            if c.wall_hit > 3:
                self.particles.sparks(c.x, c.z, c.vx, c.vz, 5)
            if c.is_player:
                if c.wall_hit > 4:
                    self.events.append(("thud", min(1.0, c.wall_hit / 25), c.human))
                elif c.wall_hit > 0.8 and self.frame % 12 == 0:
                    self.events.append(("scrape", 0.6, c.human))
            if run.crashed is None:
                veh = self.traffic.hit(c)
                if veh is not None:
                    self.crash(c, veh)
                else:
                    self._stats(c, run, dt)
            self._emit(c, inputs[3])
            tx, tz = self.road.tangent[c.idx]
            c.wrong_way = c.wrong_way + dt if c.vx * tx + c.vz * tz < -3 else 0.0
        if len(self.players) == 2:
            imp = collide(*self.players)
            if imp > 2:
                a, b = self.players
                self.particles.sparks((a.x + b.x) / 2, (a.z + b.z) / 2, a.vx, a.vz, 8)
                self.events.append(("thud", min(1.0, imp / 15), None))
        self.particles.update(dt)
        # two players: a crash puts you back on the road next to the other car
        if len(self.players) == 2:
            for p in self.players:
                run = self.run_of(p)
                if run.crashed is not None and run.crashed > CRASH_HOLD:
                    other = self.players[1 - p.human]
                    alive = self.run_of(other).crashed is None
                    a = other.progress - 6 if alive else p.progress
                    self._place_in_lane(p, a, max(12.0, other.speed * 0.8) if alive else 14.0)
                    self.runs[id(p)] = Run(p.progress)
                    self.events.append(("back", 1.0, p.human))
                    self.banner("BACK ON THE ROAD", "DISTANCE RESET", False, p.human)

    def _stats(self, c, run, dt):
        run.time += dt
        run.top = max(run.top, c.speed)
        run.distance = max(0.0, (c.progress - run.start) * SEG_LEN)
        biome = self.road.biome_at(int(c.progress))
        if biome != run.biome:
            first = run.biome is None
            run.biome = biome
            run.region_t = 0.0 if not first or c.is_player else None
        elif run.region_t is not None:
            run.region_t += dt
        if c.is_player and run.distance >= run.next_mark:
            self.banner(f"{int(run.next_mark / 1000)} KM", "KEEP GOING", False, c.human)
            self.events.append(("lap", 1.0, c.human))
            run.next_mark += MILESTONE

    def region(self, c):
        """(name, seconds shown) for the region card, or None."""
        run = self.run_of(c)
        if run.region_t is None or run.region_t > 4.0 or run.biome is None:
            return None
        return BIOME_NAMES[run.biome], run.region_t

    def _median(self, c):
        """The central barrier on the motorway: you stay on your own side."""
        if not self.road.spec["barrier"]:
            return
        lim = 0.35 + 1.05
        if c.lat < lim and c.lat > -lim:
            r = self.road.right[c.idx]
            push = lim - c.lat
            c.x += r[0] * push
            c.z += r[1] * push
            into = c.vx * r[0] + c.vz * r[1]
            if into < 0:
                c.vx -= r[0] * into * 1.3
                c.vz -= r[1] * into * 1.3
                c.wall_hit = max(c.wall_hit, abs(into))
            c.vx *= 0.97
            c.vz *= 0.97
            c.lat = lim

    def crash(self, c, veh):
        run = self.run_of(c)
        run.crashed = 0.0
        veh.crashed = True
        # bounce off: what's left of the closing speed shoves both cars apart, with a spin
        dx, dz = c.x - veh.x, c.z - veh.z
        d = math.hypot(dx, dz) or 1.0
        nx, nz = dx / d, dz / d
        vvx, vvz = math.cos(veh.a) * veh.v, math.sin(veh.a) * veh.v
        rel = (c.vx - vvx) * nx + (c.vz - vvz) * nz
        if rel < 0:
            c.vx -= nx * rel * 1.4
            c.vz -= nz * rel * 1.4
        c.vx = c.vx * 0.55 + vvx * 0.3
        c.vz = c.vz * 0.55 + vvz * 0.3
        c.a += random.uniform(-0.6, 0.6)
        c.wall_hit = 30.0
        self.particles.sparks((c.x + veh.x) / 2, (c.z + veh.z) / 2, c.vx, c.vz, 18)
        for _ in range(6):
            self.particles.emit(c.x, c.z, c.vx * 0.2, c.vz * 0.2, self.surface["smoke"], 0.6, 1.6, rise=1.4)
        if c.is_player:
            self.events.append(("crash", 1.0, c.human))
            self.banner("CRASHED", f"{run.distance / 1000:.2f} KM", True, c.human)
        else:                       # the attract cars just carry on
            run.crashed = None
            veh.crashed = False

    def _emit(self, c, handbrake):
        th = self.surface
        spd = c.speed
        if spd < 6:
            return
        if c.drifting or (handbrake and spd > 10):
            amount = max(0.15, min(1.0, (c.slip - 3.0) / 8.0))
            for wx, wz in c.rear_wheels():
                if random.random() < 0.4 * amount:
                    self.particles.emit(wx, wz, c.vx, c.vz, th["smoke"], 0.28, 1.0)
        if th.get("rain") and spd > 12 and random.random() < 0.55 * min(1.0, spd / 50):
            wx, wz = random.choice(c.rear_wheels())
            self.particles.emit(wx, wz, c.vx * 0.6, c.vz * 0.6, th["smoke"], 0.22, 0.45, rise=0.9, opacity=0.32)

    # ------------------------------------------------------------ autopilot
    def autopilot(self, c, dt, hold_speed=None):
        """Keep to a lane, follow the road, pass slower traffic. Drives the attract-mode cars and
        your car during the opening camera move."""
        road = self.road
        lanes = road.lanes_fwd
        if not hasattr(c, "ap_lane"):
            c.ap_lane = min(range(len(lanes)), key=lambda k: abs(lanes[k] - c.lat))
            c.ap_think = 0.0
        want_v = hold_speed if hold_speed is not None else getattr(c, "ap_speed", 42.0)

        def ahead(lat):
            best, sp = 1e9, None
            for v in self.traffic.vehicles:
                if abs(v.lat - lat) > 2.6:
                    continue
                rel = (v.s - c.progress) * SEG_LEN
                d = rel - v.half_l - 2.4
                if v.dir > 0 and rel > 0 and d < best:
                    best, sp = max(d, 0.1), v.v
                elif v.dir < 0 and rel > -4 and d < best:          # oncoming in this lane
                    best, sp = max(d, 0.1), -v.v
            return best, sp

        def clear(lat, fwd):
            """Nothing in that lane from just behind to `fwd` ahead (alongside included)."""
            for v in self.traffic.vehicles:
                if abs(v.lat - lat) > 2.8:
                    continue
                rel = (v.s - c.progress) * SEG_LEN
                if -(v.half_l + 14) < rel < v.half_l + fwd:
                    return False
            return True

        gap, lead_v = ahead(lanes[c.ap_lane])
        c.ap_think -= dt
        changing = abs(c.lat - lanes[c.ap_lane]) > 0.8
        if hold_speed is None and c.ap_think <= 0 and not changing:
            c.ap_think = random.uniform(0.4, 0.9)
            if gap < 70 and lead_v is not None and lead_v < want_v - 2:
                for k in (c.ap_lane + 1, c.ap_lane - 1):
                    if 0 <= k < len(lanes) and clear(lanes[k], gap + 25):
                        c.ap_lane = k
                        break
            elif c.ap_lane > 0 and clear(lanes[c.ap_lane - 1], 110):
                c.ap_lane -= 1
        lat = lanes[c.ap_lane]
        look = int((10 + c.speed * 0.45) / SEG_LEN)
        x, z, _ = road.point(c.progress + look, lat)
        err = wrap_angle(math.atan2(z - c.z, x - c.x) - c.a)
        steer = clamp(err * 2.6, -1.0, 1.0)
        target = want_v
        if lead_v is not None and gap < 90:
            target = min(target, lead_v + max(0.0, gap - 14) * 0.35)
        throttle = 1.0 if c.speed < target - 0.5 else (0.25 if c.speed < target + 1 else 0.0)
        brake = clamp((c.speed - target - 1.5) / 6.0, 0.0, 1.0)
        return throttle, brake, steer, False
