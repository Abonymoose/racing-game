"""Car physics (arcade drift model + gearbox for sound), bot driver and collisions."""
import math
import random

from config import ACCEL, BRAKE, MAX_SPEED, SEG_LEN, STEER_RATE, clamp, wrap_angle
from garage import STARTER, spec

# gearbox: road speed (units/s) at which each gear hits the redline
GEAR_TOP = [19.0, 31.0, 43.0, 54.0, 64.0, 80.0]
IDLE_RPM, REDLINE, LIMITER = 900.0, 7500.0, 7700.0
LAUNCH_BAND = (5200.0, 6600.0)     # revs at the green light for a perfect start
LAUNCHES = {"perfect": (1.45, 1.3), "spin": (0.5, 0.9), "bog": (0.65, 0.6)}   # accel x, seconds

DEFAULT_SURFACE = {"grip": 1.0, "accel": 1.0}


class Car:
    def __init__(self, track, idx, offset, name, is_player=False, build=None):
        self.track = track
        self.name = name
        self.is_player = is_player
        self.build = dict(build or STARTER)       # body / engine / tyres (garage.py)
        self.spec = spec(self.build)
        self.human = None                         # 0 / 1 for player one / two
        self.wrong_way = 0.0
        c, r = track.center[idx], track.right[idx]
        self.x = c[0] + r[0] * offset
        self.z = c[1] + r[1] * offset
        self.a = track.heading[idx]
        self.vx = self.vz = 0.0
        self.steer = 0.0
        self.slip = 0.0
        self.drifting = False
        self.off_track = False
        self.wall_hit = 0.0
        self.top_mul = 1.0
        self.idx, self.lat = track.nearest(self.x, self.z)
        self.progress = float(self.idx - track.n if self.idx > track.n // 2 else self.idx)
        self.laps_done = 0
        self.lap_start = 0.0
        self.lap_times = []
        self.finish_time = None
        self.prev_wheels = None
        # engine / gearbox (drives the sound)
        self.gear = 0
        self.rpm = IDLE_RPM
        self.shift_t = 0.0
        self.throttle_in = False
        self.lift_t = 0.0          # seconds since throttle was released (exhaust pops)
        # visuals: body roll/pitch, brake lights, reversing
        self.roll = 0.0
        self.pitch = 0.0
        self.braking = False
        self.reversing = False
        # race time this car last passed each track sample (for gaps)
        self.split = [0.0] * track.n
        # bot personality and racecraft state
        self.skill = 1.0
        self.caution = 0.66
        self.error_rate = 0.05        # chance of a mistake per corner
        self.lane = offset
        self.lane_target = offset
        self.lane_timer = random.uniform(1, 4)
        self.intent = None            # "attack" / "defend" / None (for the HUD and tests)
        self.intent_t = 0.0
        self.defend_cool = 0.0
        self.in_corner = False
        self.mistake = None           # (kind, seconds left)
        self.draft = 0.0              # 0..1: tucked in behind another car
        self.launch = None            # (kind, seconds left) off the start line
        self.boost = 0.0              # turbo: 0..1, builds with revs and throttle
        self.best_rel = None          # per track sample: time into your best lap (lap delta)

    @property
    def speed(self):
        return math.hypot(self.vx, self.vz)

    @property
    def best_lap(self):
        return min(self.lap_times) if self.lap_times else None

    def respawn(self):
        """Put the car back on the centre line facing the right way, stopped."""
        t = self.track
        c = t.center[self.idx]
        self.x, self.z = c
        self.a = t.heading[self.idx]
        self.vx = self.vz = 0.0
        self.lat = 0.0
        self.drifting = False
        self.prev_wheels = None
        self.gear = 0

    def rev(self, dt, throttle):
        """Free-revving on the grid (car not moving yet)."""
        self.throttle_in = throttle
        throttle = float(throttle)
        target = IDLE_RPM + (LIMITER - IDLE_RPM) * throttle
        rate = 2.2 + 2.8 * throttle
        self.rpm += (target - self.rpm) * min(1.0, dt * rate)
        self.lift_t = 0.0 if throttle > 0.3 else self.lift_t + dt

    def _gearbox(self, dt, vf, throttle, wheelspin):
        spd = abs(vf)
        if self.spec["electric"]:           # one gear: the motor speed follows the wheels
            self.gear = 0
            self.shift_t = 0.0
            top = MAX_SPEED * self.spec["top"]
            target = IDLE_RPM + 6800.0 * clamp(spd / top, 0.0, 1.0) + (500.0 * throttle if wheelspin else 0.0)
            self.rpm += (target - self.rpm) * min(1.0, dt * 12)
            self.throttle_in = throttle
            self.lift_t = 0.0 if throttle > 0.3 else self.lift_t + dt
            return
        if self.shift_t > 0:
            self.shift_t -= dt
        g = self.gear
        if g < len(GEAR_TOP) - 1 and spd / GEAR_TOP[g] * REDLINE > 7250:
            self.gear += 1
            self.shift_t = 0.17
        elif g > 0 and spd / GEAR_TOP[g - 1] * REDLINE < 5000:
            self.gear -= 1
            self.shift_t = 0.12
        wheel_rpm = spd / GEAR_TOP[self.gear] * REDLINE
        # at low speed the clutch slips, so the engine sits above wheel speed
        clutch = (IDLE_RPM + 300 + 2500 * throttle) * clamp(1 - spd / 14, 0, 1)
        target = max(wheel_rpm, clutch, IDLE_RPM)
        if wheelspin:
            target += 1500 * throttle
        if self.shift_t > 0 and throttle > 0.1:
            target *= 0.93
        target = min(target, LIMITER)
        self.rpm += (target - self.rpm) * min(1.0, dt * 14)
        self.throttle_in = throttle if self.shift_t <= 0 else 0.0
        self.lift_t = 0.0 if throttle > 0.3 else self.lift_t + dt

    def update(self, dt, throttle, brake, steer, handbrake, race_time, skids, laps,
               surface=DEFAULT_SURFACE):
        t = self.track
        fx, fz = math.cos(self.a), math.sin(self.a)
        rx, rz = fz, -fx
        vf = self.vx * fx + self.vz * fz
        vr = self.vx * rx + self.vz * rz
        vf_before = vf
        a_before = self.a
        # pedals are analog (0..1); keyboard and bots just send 0 or 1
        throttle, brake = float(throttle), float(brake)

        sp = self.spec
        self.off_track = abs(self.lat) > t.width / 2 + 0.5
        draft = self.draft                  # slipstream: less drag behind another car
        launch = 1.0
        if self.launch:
            kind, left = self.launch
            launch = LAUNCHES[kind][0]
            self.launch = (kind, left - dt) if left > dt else None
        top = MAX_SPEED * sp["top"] * self.top_mul * (1 + 0.07 * draft) * (0.45 if self.off_track else 1.0)
        power = 1.0
        if sp["turbo"]:                     # lag, then boost
            want = clamp((self.rpm - 2800.0) / 2600.0, 0.0, 1.0) * throttle
            self.boost += (want - self.boost) * min(1.0, dt * (1.5 if want > self.boost else 6.0))
            power = 0.8 + 0.32 * self.boost
        elif sp["electric"]:                # instant torque that tails off with speed
            power = 1.28 - 0.32 * clamp(abs(vf) / top, 0.0, 1.0) if top > 0 else 1.0
        accel = ACCEL * sp["accel"] * surface["accel"] * (1 + 0.12 * draft) * launch * power * \
            (0.3 if self.shift_t > 0 else 1.0)

        if throttle > 0 and vf < top:
            vf += accel * throttle * (1 - max(0.0, vf) / top) * dt * (1.6 if vf < 0 else 1.0)
        if brake > 0:
            if vf > 0.5:
                vf -= BRAKE * sp["brake"] * brake * (0.6 + 0.4 * surface["grip"]) * dt
            else:
                vf = max(-15.0, vf - ACCEL * 0.6 * brake * dt)
        vf -= vf * 0.45 * (1 - max(throttle, brake)) * dt      # engine braking when coasting
        vf -= vf * (0.08 + (1.6 if self.off_track else 0.0)) * dt
        if vf > top:
            vf -= (vf - top) * 1.5 * dt

        # steering
        self.steer += (steer - self.steer) * min(1.0, dt * 10)
        sf = clamp(abs(vf) / 12.0, 0.0, 1.0)
        turn = self.steer * STEER_RATE * sp["steer"] * sf / (1 + abs(vf) / 90.0)
        if handbrake:
            turn *= 1.45
        elif self.drifting:
            turn *= 1.2
        self.a += turn * dt * (1 if vf >= 0 else -1)

        # lateral grip: low grip lets the heading rotate away from the velocity = drift
        g = surface["grip"] * sp["grip"]
        if sp["loose"] > 1.0 and surface["grip"] < 0.9:       # rally body on gravel / snow
            g *= 1 + (sp["loose"] - 1) * (0.9 - surface["grip"]) / 0.35
        slide = sp["slide"]                 # drift tyres let go sooner and hold the slide longer
        if handbrake:
            grip = 1.6 * g
            vf -= vf * 0.35 * dt
        elif self.drifting:
            grip = 3.0 * g / slide ** 0.5
        else:
            grip = 9.0 * g
        vr_before = vr
        vr *= math.exp(-grip * dt)
        if slide > 1.0 and self.drifting and vf > 0:
            vf += (abs(vr_before) - abs(vr)) * (slide - 1.0) * 0.5     # the slide drives you on

        if not self.drifting and abs(vr) > 4.0 / slide and vf > 10:
            self.drifting = True
        elif self.drifting and (abs(vr) < 1.5 or vf < 6):
            self.drifting = False
        self.slip = abs(vr) if vf > 5 else 0.0

        spin = bool(self.launch and self.launch[0] == "spin")
        self._gearbox(dt, vf, throttle, handbrake or self.slip > 8 or spin)

        # body lean: roll into the turn's outside, squat/dive with accel/brake
        yaw_rate = (self.a - a_before) / dt if dt > 0 else 0.0
        long_acc = (vf - vf_before) / dt if dt > 0 else 0.0
        roll_t = clamp(yaw_rate * vf * 0.0011, -0.09, 0.09)
        pitch_t = clamp(-long_acc * 0.0012, -0.05, 0.05)
        k = min(1.0, dt * 6)
        self.roll += (roll_t - self.roll) * k
        self.pitch += (pitch_t - self.pitch) * k
        self.braking = (brake > 0.1 and vf > 0.5) or bool(handbrake)
        self.reversing = vf < -0.5

        self.vx = fx * vf + rx * vr
        self.vz = fz * vf + rz * vr
        self.x += self.vx * dt
        self.z += self.vz * dt

        # track position and soft wall
        idx_prev = self.idx
        self.idx, self.lat = t.nearest(self.x, self.z, self.idx)
        self.wall_hit = 0.0
        lim = t.wall_r if self.lat > 0 else t.wall_l       # walls can sit closer on one side
        if abs(self.lat) > lim:
            r = t.right[self.idx]
            push = (abs(self.lat) - lim) * (1 if self.lat > 0 else -1)
            self.x -= r[0] * push
            self.z -= r[1] * push
            outward = self.vx * r[0] + self.vz * r[1]
            if outward * self.lat > 0:
                self.vx -= r[0] * outward * 1.3
                self.vz -= r[1] * outward * 1.3
                self.wall_hit = abs(outward)
            self.vx *= 0.97
            self.vz *= 0.97
            self.lat = math.copysign(lim, self.lat)

        d = self.idx - idx_prev
        if d < -t.n // 2:
            d += t.n
        elif d > t.n // 2:
            d -= t.n
        self.progress += d
        for k in range(1, d + 1):
            self.split[(idx_prev + k) % t.n] = race_time
        if self.finish_time is None:
            done = int(self.progress // t.n)
            if done > self.laps_done:
                self.laps_done = done
                self.lap_times.append(race_time - self.lap_start)
                self.lap_start = race_time
                if done >= laps:
                    self.finish_time = race_time

        # skid marks from rear wheels
        fx, fz = math.cos(self.a), math.sin(self.a)
        rx, rz = fz, -fx
        if self.drifting or (handbrake and self.speed > 8):
            wheels = self.rear_wheels()
            if self.prev_wheels:
                for p, q in zip(self.prev_wheels, wheels):
                    skids.append((p, q))
            self.prev_wheels = wheels
        else:
            self.prev_wheels = None

    def rear_wheels(self):
        fx, fz = math.cos(self.a), math.sin(self.a)
        rx, rz = fz, -fx
        back = 1.4 * self.spec["length"]
        return [(self.x - fx * back + rx * s, self.z - fz * back + rz * s) for s in (-0.85, 0.85)]


MISTAKES = (("wide", 1.3), ("lockup", 0.45), ("bog", 1.0))


def corner_speed(car, surface):
    """A comfortable speed for what's coming up (the bots' judgement at medium caution)."""
    window = int((25 + car.speed * 0.9) / SEG_LEN)
    curv = car.track.curvature_ahead(car.idx, window)
    grip = surface["grip"] * car.spec["grip"]
    return MAX_SPEED * car.spec["top"] * clamp(1.15 - curv * 0.62 / grip ** 0.6, 0.3, 1.0)


def brake_assist(car, inputs, surface):
    """Assist: lift and brake for corners when you're coming in too fast."""
    throttle, brake, steer, hb = inputs
    target = corner_speed(car, surface) + 2.5
    over = car.speed - target
    if over > 0:
        throttle = min(throttle, 0.0 if over > 2 else 0.5)
    if over > 5:
        brake = max(brake, clamp((over - 5) / 8, 0.35, 0.8))
    return throttle, brake, steer, hb


def bot_inputs(car, cars, player, dt, rubber=True, surface=DEFAULT_SURFACE):
    """The bot driver: follow a lane on the track, brake for corners, and race the others.

    Racecraft: attack a slower car ahead (inside of the next corner if there is one, else
    the side with more room, and brake a touch later), defend the inside once when someone
    is close behind, never steer into a car alongside, back off rather than rear-end, use
    the slipstream, and now and then make a mistake (more often under pressure)."""
    t = car.track
    sp = car.speed
    lane_max = t.width / 2 - 2.5
    fx, fz = math.cos(car.a), math.sin(car.a)
    car.intent_t = max(0.0, car.intent_t - dt)
    car.defend_cool = max(0.0, car.defend_cool - dt)
    if car.intent_t <= 0:
        car.intent = None

    # the next corner: which side is the inside, and how hard is it
    window = int((25 + sp * 0.9) / SEG_LEN)
    turn = t.turn_ahead(car.idx + 2, window)
    inside = -1.0 if turn > 0 else 1.0
    corner = abs(turn) > 0.32

    # traffic around us, in our own frame
    ahead = behind = None
    beside = []
    for o in cars:
        if o is car:
            continue
        dx, dz = o.x - car.x, o.z - car.z
        lon = dx * fx + dz * fz
        latd = o.lat - car.lat
        if 0 < lon < 30 and abs(latd) < 3.6 and (ahead is None or lon < ahead[0]):
            ahead = (lon, o, latd)
        elif -12 < lon < 0 and abs(latd) < 5 and (behind is None or lon > behind[0]):
            behind = (lon, o, latd)
        if -4.8 < lon < 4.8 and abs(latd) < 3.4:
            beside.append(latd)

    # lane choice: wander a little, aim for the inside at corners
    car.lane_timer -= dt
    if car.lane_timer <= 0:
        car.lane_timer = random.uniform(2, 5)
        car.lane_target = random.uniform(-lane_max * 0.6, lane_max * 0.6)
    if corner and car.intent is None:
        car.lane_target = inside * lane_max * 0.45
    if ahead and (sp > ahead[1].speed - 0.5 or ahead[0] < 12):
        # attack: go for the inside of the corner, or wherever there's more room
        o = ahead[1]
        if corner:
            side = inside
        else:
            side = -1.0 if (o.lat + lane_max) > (lane_max - o.lat) else 1.0
        car.lane_target = o.lat + side * 4.6
        car.intent, car.intent_t = "attack", 1.5
        car.lane_timer = 1.5
    elif behind and corner and car.defend_cool <= 0 and behind[1].speed > sp - 3:
        # defend: cover the inside once, then hold the line (no weaving)
        car.lane_target = inside * lane_max * 0.6
        car.intent, car.intent_t = "defend", 1.2
        car.defend_cool = 3.5
        car.lane_timer = 1.5
    car.lane_target = clamp(car.lane_target, -lane_max, lane_max)
    for latd in beside:                       # somebody alongside: don't squeeze them
        if (car.lane_target - car.lat) * latd > 0:
            car.lane_target = car.lat
    car.lane += (car.lane_target - car.lane) * min(1.0, dt * 1.5)

    look = int((10 + sp * 0.45) / SEG_LEN)
    i = (car.idx + look) % t.n
    c, r = t.center[i], t.right[i]
    tx, tz = c[0] + r[0] * car.lane, c[1] + r[1] * car.lane
    err = wrap_angle(math.atan2(tz - car.z, tx - car.x) - car.a)
    steer = clamp(err * 2.8, -1.0, 1.0)

    curv = t.curvature_ahead(car.idx, window)
    grip = surface["grip"] * car.spec["grip"]
    caution = car.caution * (0.92 if car.intent == "attack" else 1.0)      # brave on the attack
    target = MAX_SPEED * car.spec["top"] * (1 + 0.07 * car.draft) *         clamp(1.15 - curv * 0.62 * caution / 0.66 / grip ** 0.6, 0.3, 1.0)
    if ahead and ahead[0] < 10 and abs(ahead[2]) < 2.6:
        # boxed in: don't drive into the back of them
        target = min(target, ahead[1].speed + 2.5 * ahead[0] / 10)

    # mistakes: rolled once per corner entry
    if corner and not car.in_corner and car.mistake is None and not car.is_player:
        pressure = 2.0 if behind and behind[0] > -8 else 1.0
        if random.random() < car.error_rate * pressure:
            kind, secs = random.choice(MISTAKES)
            car.mistake = (kind, secs)
    car.in_corner = corner

    car.top_mul = car.skill
    if rubber and player is not None and player.finish_time is None:
        gap = car.progress - player.progress
        car.top_mul = clamp(car.skill - gap * 0.0004, car.skill - 0.07, car.skill + 0.04)

    throttle = 1.0 if sp < target else 0.0
    brake = 1.0 if sp > target + 6 else 0.0
    handbrake = abs(err) > 0.45 and sp > 32 and surface["grip"] > 0.8
    if car.mistake:
        kind, left = car.mistake
        left -= dt
        car.mistake = (kind, left) if left > 0 else None
        if kind == "wide":                    # in too hot: carries speed, turns in late
            throttle, brake = (1.0 if sp < target * 1.12 else 0.0), 0.0
            steer *= 0.7
        elif kind == "lockup":                # stamps on the brakes, slides straight on
            throttle, brake, handbrake = 0.0, 1.0, False
            steer *= 0.4
        else:                                 # bogged down on the exit
            throttle = min(throttle, 0.55)
    return throttle, brake, steer, handbrake


CIRCLE_OFF, CIRCLE_R = 1.25, 1.15     # each car = two circles along its length


def _circles(c):
    off = CIRCLE_OFF * c.spec["length"]
    fx, fz = math.cos(c.a), math.sin(c.a)
    return ((c.x + fx * off, c.z + fz * off), (c.x - fx * off, c.z - fz * off))


def collide(a, b):
    """Push overlapping cars apart; returns the impulse (for sound/sparks)."""
    dx, dz = b.x - a.x, b.z - a.z
    if dx * dx + dz * dz > 36:            # far apart: cheap reject
        return 0.0
    best = None
    lim = 2 * CIRCLE_R
    for pa in _circles(a):
        for pb in _circles(b):
            ex, ez = pb[0] - pa[0], pb[1] - pa[1]
            d = math.hypot(ex, ez)
            if 0 < d < lim and (best is None or d < best[0]):
                best = (d, ex / d, ez / d)
    if best is None:
        return 0.0
    d, nx, nz = best
    push = (lim - d) / 2
    a.x -= nx * push
    a.z -= nz * push
    b.x += nx * push
    b.z += nz * push
    rel = (b.vx - a.vx) * nx + (b.vz - a.vz) * nz
    if rel < 0:
        imp = -rel * 0.6
        a.vx -= nx * imp
        a.vz -= nz * imp
        b.vx += nx * imp
        b.vz += nz * imp
        return imp
    return 0.0
