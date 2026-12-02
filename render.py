"""Pseudo-3D world renderer (painter's algorithm, flat-shaded greyscale).

Draw order: sky gradient + sky objects + mountains, ground gradient, shoulders,
road surface/markings, decals (start line, grid, skids), then every 3D object
(scenery, cars, particles) sorted far to near. Post: speed lines, snow, vignette.
"""
import math
import random
from collections import OrderedDict
from pathlib import Path

import pygame

import numpy as np

from envs import STYLE as ENV_STYLE

from config import (BLACK, CAMERAS, FOCAL, GREEN, H, MAX_SPEED, NEAR, QUALITY, RED, THEMES, W,
                    WHITE, blend, blend_theme, clamp, wrap_angle)
from scenery import Scenery


# ---------------------------------------------------------------- camera / 3D
class Camera:
    def __init__(self):
        self.x = self.y = self.z = 0.0
        self.yaw = self.heading = 0.0
        self.ca, self.sa = 1.0, 0.0
        self.focal = self.base_focal = FOCAL
        self.fov_kick = True          # widen the view with speed (Motion FX setting)
        self.set_pitch(0.16)

    def set_pitch(self, p):
        self.cp, self.sp = math.cos(p), math.sin(p)
        self.horizon = H / 2 - math.tan(p) * self.focal

    def follow(self, car, dt, mode="CHASE", snap=False, yaw_offset=0.0, shake=0.0, look=False,
               dist_add=0.0):
        """Chase the car. yaw_offset swings the camera around it; with look=True the view
        turns with it too (cinematic side/front shots), otherwise it keeps facing ahead."""
        dist, height, pitch = CAMERAS[mode]
        # FOV kick: widen the view as speed builds
        r = clamp(car.speed / MAX_SPEED, 0.0, 1.0) if self.fov_kick else 0.0
        self.focal = self.base_focal * (1.0 - 0.13 * r * r)
        self.set_pitch(pitch)
        if snap or mode == "BUMPER":
            self.heading = car.a
        else:
            self.heading += wrap_angle(car.a - self.heading) * min(1.0, dt * 4.5)
        if mode != "BUMPER":
            dist += car.speed * 0.03
        dist += dist_add
        yaw = self.heading + yaw_offset
        self.x = car.x - math.cos(yaw) * dist
        self.z = car.z - math.sin(yaw) * dist
        self.y = height
        if shake > 0:
            self.x += random.uniform(-shake, shake) * 0.5
            self.z += random.uniform(-shake, shake) * 0.5
            self.y += random.uniform(-shake, shake) * 0.3
        self.yaw = yaw if look else self.heading
        self.ca, self.sa = math.cos(self.yaw), math.sin(self.yaw)

    def to_cam(self, px, py, pz):
        dx, dy, dz = px - self.x, py - self.y, pz - self.z
        f = dx * self.ca + dz * self.sa
        r = dx * self.sa - dz * self.ca
        return (r, f * self.sp + dy * self.cp, f * self.cp - dy * self.sp)

    def project(self, c):
        r, up, d = c
        sx = W / 2 + r / d * self.focal
        sy = H / 2 - up / d * self.focal
        if -20000 < sx < 20000 and -20000 < sy < 20000:
            return (sx, sy)
        return (clamp(sx, -20000, 20000), clamp(sy, -20000, 20000))


def clip_poly(pts):
    out = []
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        ain, bin_ = a[2] >= NEAR, b[2] >= NEAR
        if ain:
            out.append(a)
        if ain != bin_:
            t = (NEAR - a[2]) / (b[2] - a[2])
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, NEAR))
    return out


_X0, _Y0, _X1, _Y1 = -2.0, -2.0, W + 2.0, H + 2.0
FULL_W, FULL_H = W, H


def _set_dims(w, h):
    """The renderer draws into a viewport (the whole window, or half of it in split screen).
    W and H are module globals so every projection and clip in here follows the viewport."""
    global W, H, _X1, _Y1
    W, H = w, h
    _X1, _Y1 = w + 2.0, h + 2.0


def _clip_edge(pts, axis, lim, keep_greater):
    out = []
    a = pts[-1]
    for b in pts:
        ain = (a[axis] >= lim) if keep_greater else (a[axis] <= lim)
        bin_ = (b[axis] >= lim) if keep_greater else (b[axis] <= lim)
        if ain != bin_:
            t = (lim - a[axis]) / (b[axis] - a[axis])
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        if bin_:
            out.append(b)
        a = b
    return out


def fillpoly(surf, col, pts):
    """pygame.draw.polygon, but clipped to the screen first.

    pygame's fill cost grows with how far a polygon reaches off-screen (near-camera
    geometry projects to coordinates in the thousands), so clip in 2D before drawing.
    """
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    mnx, mxx, mny, mxy = min(xs), max(xs), min(ys), max(ys)
    if mxx < _X0 or mnx > _X1 or mxy < _Y0 or mny > _Y1:
        return
    if mnx < _X0:
        pts = _clip_edge(pts, 0, _X0, True)
    if mxx > _X1 and pts:
        pts = _clip_edge(pts, 0, _X1, False)
    if mny < _Y0 and pts:
        pts = _clip_edge(pts, 1, _Y0, True)
    if mxy > _Y1 and pts:
        pts = _clip_edge(pts, 1, _Y1, False)
    if len(pts) >= 3:
        pygame.draw.polygon(surf, col, pts)


def clip_line(a, b):
    if a[2] < NEAR and b[2] < NEAR:
        return None
    if a[2] < NEAR or b[2] < NEAR:
        if a[2] < NEAR:
            a, b = b, a
        t = (NEAR - a[2]) / (b[2] - a[2])
        b = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, NEAR)
    return a, b


# ---------------------------------------------------------------- particles
class Particles:
    """World-space puffs (tyre smoke, dust, snow spray) and sparks."""

    MAX = 170

    def __init__(self, cap=None):
        self.items = []
        self.cap = cap or self.MAX

    def emit(self, x, z, vx, vz, color, size=0.9, life=1.1, rise=1.2, opacity=0.6):
        if len(self.items) >= self.cap:
            self.items.pop(0)
        self.items.append([x, 0.3, z,
                           vx * 0.15 + random.uniform(-1.5, 1.5), rise * random.uniform(0.6, 1.4),
                           vz * 0.15 + random.uniform(-1.5, 1.5),
                           0.0, life * random.uniform(0.7, 1.3), size, color, 0, opacity])

    def sparks(self, x, z, vx, vz, count=6):
        for _ in range(count):
            if len(self.items) >= self.cap:
                self.items.pop(0)
            a = random.uniform(0, 2 * math.pi)
            sp = random.uniform(4, 14)
            self.items.append([x, random.uniform(0.2, 0.7), z,
                               vx * 0.6 + math.cos(a) * sp, random.uniform(2, 6),
                               vz * 0.6 + math.sin(a) * sp,
                               0.0, random.uniform(0.15, 0.4), 0.0, WHITE, 1, 1.0])

    def update(self, dt):
        keep = []
        for p in self.items:
            p[6] += dt
            if p[6] >= p[7]:
                continue
            p[0] += p[3] * dt
            p[1] += p[4] * dt
            p[2] += p[5] * dt
            if p[10]:                     # sparks fall
                p[4] -= 25 * dt
                if p[1] < 0:
                    p[1], p[4] = 0, -p[4] * 0.4
            else:
                p[3] *= 0.96
                p[5] *= 0.96
                p[8] += dt * 0.5          # puffs grow as they spread
            keep.append(p)
        self.items = keep


class SkidBuffer:
    """Ring buffer of skid-mark segments (x0, z0, x1, z1) for vectorised drawing."""

    def __init__(self, cap=1500):
        self.a = np.zeros((cap, 4))
        self.cap = cap
        self.n = 0
        self.i = 0

    def append(self, seg):
        (x0, z0), (x1, z1) = seg
        row = self.a[self.i]
        row[0], row[1], row[2], row[3] = x0, z0, x1, z1
        self.i = (self.i + 1) % self.cap
        if self.n < self.cap:
            self.n += 1

    def clear(self):
        self.n = self.i = 0

    def view(self):
        return self.a[:self.n]

    def __len__(self):
        return self.n


# ---------------------------------------------------------------- car mesh
# Each body: side profile (forward, height, half-width), counter-clockwise from the front
# bottom, one face kind per profile segment; side windows; wheel base (+/- forward) and
# track (half-width at the wheels); lamps; and an optional rear wing.
FACE_KIND = ["nose", "hood", "glass", "roof", "glass", "deck", "tail"]
BODY_SHAPES = {
    "COUPE": dict(
        profile=[(2.30, 0.30, 0.90), (2.38, 0.58, 0.88), (1.05, 0.80, 0.95), (0.20, 1.30, 0.70),
                 (-0.85, 1.32, 0.70), (-1.60, 0.93, 0.92), (-2.28, 0.90, 0.95), (-2.30, 0.30, 0.95)],
        window=[(0.95, 0.86, 0.93), (0.25, 1.24, 0.74), (-0.80, 1.26, 0.74), (-1.45, 0.96, 0.91)],
        wheelbase=1.45, track=0.99, length=2.35, width=1.0,
        tail_x=-2.31, tail_y=(0.62, 0.80), head_x=2.36, head_y=(0.40, 0.52),
        wing=dict(x0=-1.95, x1=-2.40, y=1.20, half=0.95, strut_x=-2.15, strut_y0=0.92, strut_w=0.6),
    ),
    "SPRINT": dict(        # short, tall hatchback with a roof spoiler
        profile=[(1.98, 0.30, 0.88), (2.04, 0.60, 0.86), (1.08, 0.84, 0.92), (0.32, 1.40, 0.74),
                 (-1.12, 1.42, 0.74), (-1.86, 1.00, 0.90), (-2.00, 0.94, 0.92), (-2.02, 0.30, 0.92)],
        window=[(0.98, 0.88, 0.94), (0.35, 1.35, 0.77), (-1.06, 1.37, 0.77), (-1.74, 1.03, 0.91)],
        wheelbase=1.25, track=0.97, length=2.06, width=0.97,
        tail_x=-2.03, tail_y=(0.64, 0.86), head_x=2.05, head_y=(0.40, 0.53),
        wing=dict(x0=-0.98, x1=-1.34, y=1.47, half=0.76, strut_x=None),
    ),
    "GT": dict(            # long, low, wide wedge with a tall wing
        profile=[(2.62, 0.26, 0.94), (2.70, 0.46, 0.92), (1.20, 0.72, 1.02), (0.10, 1.10, 0.76),
                 (-1.00, 1.12, 0.76), (-2.00, 0.84, 1.00), (-2.62, 0.82, 1.02), (-2.65, 0.28, 1.02)],
        window=[(1.05, 0.78, 1.00), (0.15, 1.05, 0.79), (-0.92, 1.07, 0.79), (-1.78, 0.87, 0.98)],
        wheelbase=1.66, track=1.04, length=2.70, width=1.06,
        tail_x=-2.66, tail_y=(0.56, 0.72), head_x=2.71, head_y=(0.33, 0.42),
        wing=dict(x0=-2.22, x1=-2.76, y=1.34, half=1.06, strut_x=-2.45, strut_y0=0.84, strut_w=0.7),
    ),
}
# the second tier of race bodies
BODY_SHAPES.update({
    "ROADSTER": dict(      # open top: a windscreen, then the cockpit, then the tonneau
        profile=[(2.05, 0.28, 0.86), (2.12, 0.52, 0.84), (0.55, 0.74, 0.92), (0.12, 1.04, 0.80),
                 (-0.12, 0.80, 0.80), (-1.05, 0.86, 0.88), (-1.95, 0.84, 0.90), (-2.0, 0.28, 0.90)],
        kinds=["nose", "hood", "glass", "glass", "roof", "deck", "tail"], window=None,
        wheelbase=1.22, track=0.95, length=2.05, width=0.92,
        tail_x=-2.01, tail_y=(0.5, 0.7), head_x=2.13, head_y=(0.36, 0.48), wing=None),
    "MUSCLE": dict(        # long bonnet, fastback, ducktail
        profile=[(2.45, 0.32, 0.98), (2.52, 0.70, 0.98), (0.75, 0.92, 1.0), (0.05, 1.36, 0.80),
                 (-0.75, 1.38, 0.80), (-1.95, 1.0, 0.98), (-2.48, 0.98, 1.0), (-2.52, 0.32, 1.0)],
        window=[(0.7, 0.98, 0.99), (0.1, 1.30, 0.82), (-0.70, 1.32, 0.82), (-1.6, 1.05, 0.96)],
        wheelbase=1.55, track=1.02, length=2.5, width=1.02,
        tail_x=-2.53, tail_y=(0.62, 0.86), head_x=2.53, head_y=(0.42, 0.6),
        wing=dict(x0=-2.2, x1=-2.55, y=1.06, half=0.96, strut_x=None)),
    "PROTO": dict(         # flat, wide, a narrow canopy and a huge wing
        profile=[(2.75, 0.18, 1.0), (2.85, 0.36, 0.98), (1.2, 0.62, 1.05), (0.4, 1.02, 0.55),
                 (-0.6, 1.04, 0.55), (-1.6, 0.80, 1.04), (-2.70, 0.72, 1.06), (-2.75, 0.22, 1.06)],
        window=[(1.0, 0.66, 0.99), (0.42, 0.98, 0.6), (-0.55, 1.0, 0.6), (-1.2, 0.82, 0.92)],
        wheelbase=1.75, track=1.04, length=2.8, width=1.06,
        tail_x=-2.76, tail_y=(0.4, 0.56), head_x=2.86, head_y=(0.24, 0.33),
        wing=dict(x0=-2.25, x1=-2.85, y=1.32, half=1.06, strut_x=-2.5, strut_y0=0.76, strut_w=0.5)),
    "RALLY": dict(         # a tall hatch on raised suspension with a big rear wing
        profile=[(2.0, 0.36, 0.90), (2.08, 0.70, 0.88), (1.1, 0.92, 0.94), (0.35, 1.50, 0.76),
                 (-1.0, 1.52, 0.76), (-1.75, 1.12, 0.92), (-2.05, 1.06, 0.94), (-2.08, 0.36, 0.94)],
        window=[(1.0, 0.98, 0.95), (0.4, 1.44, 0.78), (-0.95, 1.46, 0.78), (-1.62, 1.14, 0.92)],
        wheelbase=1.3, track=1.0, length=2.1, width=0.98, wheel_r=0.42,
        tail_x=-2.09, tail_y=(0.7, 0.92), head_x=2.09, head_y=(0.48, 0.62),
        wing=dict(x0=-1.72, x1=-2.2, y=1.45, half=0.9, strut_x=-1.95, strut_y0=1.08, strut_w=0.55)),
    "SUPER": dict(         # a mid-engined wedge
        profile=[(2.55, 0.26, 0.98), (2.62, 0.40, 0.96), (1.0, 0.70, 1.02), (0.0, 1.08, 0.78),
                 (-0.9, 1.10, 0.78), (-1.9, 0.86, 1.02), (-2.5, 0.84, 1.04), (-2.55, 0.30, 1.04)],
        window=[(0.9, 0.74, 1.0), (0.05, 1.03, 0.80), (-0.85, 1.05, 0.80), (-1.6, 0.88, 0.98)],
        wheelbase=1.6, track=1.04, length=2.6, width=1.04,
        tail_x=-2.56, tail_y=(0.5, 0.68), head_x=2.63, head_y=(0.30, 0.38),
        wing=dict(x0=-2.05, x1=-2.6, y=1.28, half=1.04, strut_x=-2.3, strut_y0=0.86, strut_w=0.65)),
})

# traffic on the highway: no wings, plain paint, bigger wheels on the trucks and buses
_TRAFFIC_LAMPS = dict(wing=None, traffic=True)
BODY_SHAPES.update({
    "SEDAN": dict(
        profile=[(2.32, 0.32, 0.9), (2.36, 0.66, 0.9), (1.05, 0.86, 0.95), (0.25, 1.42, 0.78),
                 (-1.0, 1.44, 0.78), (-1.75, 0.98, 0.93), (-2.3, 0.95, 0.95), (-2.34, 0.32, 0.95)],
        window=[(0.98, 0.92, 0.94), (0.3, 1.36, 0.8), (-0.95, 1.38, 0.8), (-1.62, 1.0, 0.92)],
        wheelbase=1.4, track=0.97, length=2.35, width=1.0, kinds=list(FACE_KIND),
        tail_x=-2.35, tail_y=(0.62, 0.82), head_x=2.37, head_y=(0.45, 0.6), **_TRAFFIC_LAMPS),
    "HATCH": dict(
        profile=[(1.98, 0.32, 0.88), (2.04, 0.64, 0.86), (1.05, 0.88, 0.92), (0.3, 1.46, 0.76),
                 (-1.2, 1.48, 0.76), (-1.9, 1.1, 0.9), (-2.02, 1.0, 0.92), (-2.04, 0.32, 0.92)],
        window=[(0.98, 0.92, 0.93), (0.33, 1.4, 0.78), (-1.12, 1.42, 0.78), (-1.78, 1.12, 0.9)],
        wheelbase=1.25, track=0.95, length=2.05, width=0.95, kinds=list(FACE_KIND),
        tail_x=-2.05, tail_y=(0.66, 0.9), head_x=2.05, head_y=(0.42, 0.56), **_TRAFFIC_LAMPS),
    "VAN": dict(
        profile=[(2.55, 0.35, 1.02), (2.6, 0.85, 1.02), (1.85, 1.25, 1.0), (1.15, 2.2, 0.96),
                 (-2.55, 2.25, 0.96), (-2.62, 2.1, 1.02), (-2.62, 0.35, 1.02)],
        window=[(1.78, 1.32, 1.0), (1.2, 2.1, 0.97), (0.35, 2.12, 0.97), (0.35, 1.32, 1.0)],
        kinds=["nose", "hood", "glass", "roof", "deck", "tail"],
        wheelbase=1.6, track=1.0, length=2.62, width=1.02,
        tail_x=-2.63, tail_y=(0.7, 1.0), head_x=2.61, head_y=(0.55, 0.72), **_TRAFFIC_LAMPS),
    "TRUCK": dict(
        profile=[(6.3, 0.55, 1.25), (6.32, 1.6, 1.25), (6.05, 3.0, 1.2), (4.9, 3.15, 1.2), (4.6, 3.25, 1.2),
                 (4.5, 4.0, 1.3), (-6.3, 4.0, 1.3), (-6.3, 0.7, 1.3)],
        window=[(5.95, 1.9, 1.22), (5.55, 2.9, 1.21), (4.95, 2.9, 1.21), (4.95, 1.9, 1.22)],
        kinds=["nose", "glass", "roof", "roof", "deck", "roof", "tail"],
        wheelbase=4.6, axles=(4.6, -3.1, -4.6), wheel_r=0.55, track=1.05, length=6.3, width=1.3,
        tail_x=-6.31, tail_y=(0.8, 1.15), head_x=6.33, head_y=(0.75, 0.95), **_TRAFFIC_LAMPS),
    "BUS": dict(
        profile=[(6.0, 0.45, 1.25), (6.05, 1.2, 1.25), (5.9, 3.0, 1.22), (5.6, 3.3, 1.2), (-5.95, 3.3, 1.2),
                 (-6.0, 3.0, 1.22), (-6.0, 0.45, 1.25)],
        window=[(5.4, 1.5, 1.26), (5.4, 2.75, 1.26), (-5.4, 2.75, 1.26), (-5.4, 1.5, 1.26)],
        kinds=["nose", "glass", "roof", "roof", "deck", "tail"],
        wheelbase=3.9, axles=(3.9, -3.6), wheel_r=0.5, track=1.05, length=6.0, width=1.25,
        tail_x=-6.01, tail_y=(0.7, 1.1), head_x=6.06, head_y=(0.6, 0.85), **_TRAFFIC_LAMPS),
})
LIGHT = (0.35, 0.85, -0.4)


def _profile_normals(profile):
    out = []
    for k in range(len(profile) - 1):
        (f0, y0, _), (f1, y1, _) = profile[k], profile[k + 1]
        dx, dy = f1 - f0, y1 - y0
        ln = math.hypot(dx, dy)
        out.append((dy / ln, -dx / ln))       # outward for a CCW profile
    return out


class _CarMesh:
    """Static vertex/face tables for one body, so each car is one numpy transform.

    Faces carry a local normal (forward, right, up) and a centre vertex; back-face
    culling and shading are then vectorised over all faces."""

    def __init__(self, shape):
        self.verts, self._ix = [], {}
        self.normals, self.centers = [], []
        profile = shape["profile"]
        normals = _profile_normals(profile)
        wb, tr = shape["wheelbase"], shape["track"]
        L, Wd = shape["length"], shape["width"]

        def v(lf, lr, y):
            key = (round(lf, 4), round(lr, 4), round(y, 4))
            if key not in self._ix:
                self._ix[key] = len(self.verts)
                self.verts.append(key)
            return self._ix[key]

        def face(idx, n_lf, n_lr, n_y):
            pts = [self.verts[i] for i in idx]
            c = v(sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts),
                  sum(p[2] for p in pts) / len(pts))
            self.normals.append((n_lf, n_lr, n_y))
            self.centers.append(c)
            return len(self.normals) - 1

        self.ORIGIN = v(0, 0, 0)
        self.SHADOW = [v(lf, lr, 0.02) for lf, lr in
                       ((L, -0.70 * Wd), (L, 0.70 * Wd), (L - 0.30, Wd), (-L + 0.30, Wd),
                        (-L, 0.70 * Wd), (-L, -0.70 * Wd), (-L + 0.30, -Wd), (L - 0.30, -Wd))]
        axles = shape.get("axles", (wb, -wb))
        wr = shape.get("wheel_r", 0.37)
        kinds = shape.get("kinds", FACE_KIND)
        wheels = [(ax, side) for ax in axles for side in (1, -1)]
        self.TREADS = []
        for wf, side in wheels:
            for face_lf, nsign in ((wf - wr * 0.97, -1), (wf + wr * 0.97, 1)):
                idx = [v(face_lf, side * (tr - 0.29), 0.0), v(face_lf, side * (tr - 0.01), 0.0),
                       v(face_lf, side * (tr - 0.01), wr * 0.84), v(face_lf, side * (tr - 0.29), wr * 0.84)]
                self.TREADS.append((face(idx, nsign, 0, 0), idx))
        self.BODY = []
        for k in range(len(profile) - 1):
            (f0, y0, w0), (f1, y1, w1) = profile[k], profile[k + 1]
            nl, ny = normals[k]
            idx = [v(f0, -w0, y0), v(f0, w0, y0), v(f1, w1, y1), v(f1, -w1, y1)]
            self.BODY.append((face(idx, nl, 0, ny), kinds[k], idx, k))
        self.WINDOWS, self.WHEELS = {}, {}
        for side in (-1, 1):
            idx = [v(f, side * w, y) for f, y, w in profile]
            self.BODY.append((face(idx, 0, side, 0), "side", idx, side))
            self.WINDOWS[side] = [v(f, side * (w + 0.015), y) for f, y, w in (shape["window"] or [])]
            self.WHEELS[side] = []
            for wf, ws in wheels:
                if ws != side:
                    continue
                ring = [v(wf + wr * 1.03 * math.cos(q * math.pi / 6), side * tr,
                          wr + wr * math.sin(q * math.pi / 6)) for q in range(12)]
                hub = [v(wf + wr * 0.49 * math.cos(q * math.pi / 4), side * (tr + 0.01),
                         wr + wr * 0.49 * math.sin(q * math.pi / 4)) for q in range(8)]
                self.WHEELS[side].append((ring, hub))
        tx, (ty0, ty1) = shape["tail_x"], shape["tail_y"]
        self.TAIL_LAMPS = [[v(tx, side * a_, y) for a_, y in
                            ((0.42, ty0), (0.84, ty0), (0.84, ty1), (0.42, ty1))] for side in (-1, 1)]
        hx, (hy0, hy1) = shape["head_x"], shape["head_y"]
        self.HEAD_LAMPS = [[v(hx, side * a_, y) for a_, y in
                            ((0.45, hy0), (0.80, hy0), (0.80, hy1), (0.45, hy1))] for side in (-1, 1)]
        wg = shape["wing"]
        self.WING, self.STRUTS = [], []
        if wg:
            x0, x1, y, hw = wg["x0"], wg["x1"], wg["y"], wg["half"]
            wt = [v(x0, -hw, y), v(x0, hw, y), v(x1, hw, y + 0.04), v(x1, -hw, y + 0.04)]
            wbk = [v(x1, -hw, y - 0.12), v(x1, hw, y - 0.12), v(x1, hw, y + 0.04), v(x1, -hw, y + 0.04)]
            self.WING = [(face(wt, 0, 0, 1), "wing", wt, 0), (face(wbk, -1, 0, 0), "wing", wbk, 0)]
            if wg.get("strut_x") is not None:
                self.STRUTS = [(v(wg["strut_x"], s_, wg["strut_y0"]), v(wg["strut_x"], s_, y))
                               for s_ in (-wg["strut_w"], wg["strut_w"])]

        self.DECALS = {"PLAIN": {}} if shape.get("traffic") else self._liveries(profile, shape, v)

        arr = np.array(self.verts, dtype=float)
        self.LF, self.LR, self.Y = arr[:, 0].copy(), arr[:, 1].copy(), arr[:, 2].copy()
        nrm = np.array(self.normals, dtype=float)
        self.NLF, self.NLR, self.NY = nrm[:, 0].copy(), nrm[:, 1].copy(), nrm[:, 2].copy()
        self.CENTER = np.array(self.centers, dtype=int)


    @staticmethod
    def _liveries(profile, shape, v):
        """Livery decals: {livery: {face key: [vertex index lists]}}. Face keys are the profile
        segment index (nose, hood, roof, deck, tail...) or ("side", -1 / 1). Each decal lies in
        its face's plane and is drawn straight after that face."""
        kinds = shape.get("kinds", FACE_KIND)
        top = [k for k, kind in enumerate(kinds) if kind not in ("glass", "nose", "tail")]

        def band(k, lo, hi):
            (f0, y0, _), (f1, y1, _) = profile[k], profile[k + 1]
            return [v(f0, lo, y0), v(f0, hi, y0), v(f1, hi, y1), v(f1, lo, y1)]

        out = {"PLAIN": {}}
        out["STRIPE"] = {k: [("d", band(k, -0.24, 0.24))] for k in top}
        out["TWIN"] = {k: [("d", band(k, -0.34, -0.16)), ("d", band(k, 0.16, 0.34))] for k in top}
        # roundel: a ring with a "1" on each door, just proud of the body side
        wmax = max(w for _, _, w in profile[:3] + profile[-3:])
        cf = shape["wheelbase"] * 0.15

        def disc(sd, rx, ry, lat):
            return [v(cf + rx * math.cos(q * math.pi / 8), sd * lat, 0.58 + ry * math.sin(q * math.pi / 8))
                    for q in range(16)]

        def bar(sd, lat):
            return [v(cf - 0.035, sd * lat, 0.44), v(cf + 0.035, sd * lat, 0.44),
                    v(cf + 0.035, sd * lat, 0.72), v(cf - 0.035, sd * lat, 0.72)]
        out["ROUNDEL"] = {("side", sd): [("d", disc(sd, 0.36, 0.3, wmax + 0.02)),
                                         ("b", disc(sd, 0.28, 0.23, wmax + 0.025)),
                                         ("d", bar(sd, wmax + 0.03))] for sd in (-1, 1)}
        # chequered roof: 2 x 4 squares on the roof panel
        k = kinds.index("roof")
        (f0, y0, w0), (f1, y1, w1) = profile[k], profile[k + 1]
        squares = []
        for i in range(4):
            for j in range(2):
                if (i + j) % 2:
                    continue
                a, b = i / 4, (i + 1) / 4
                fa, fb = f0 + (f1 - f0) * a, f0 + (f1 - f0) * b
                ya, yb = y0 + (y1 - y0) * a, y0 + (y1 - y0) * b
                wa, wb = w0 + (w1 - w0) * a, w0 + (w1 - w0) * b
                la, ra = (-wa, 0.0) if j == 0 else (0.0, wa)
                lb, rb = (-wb, 0.0) if j == 0 else (0.0, wb)
                squares.append(("d", [v(fa, la, ya), v(fa, ra, ya), v(fb, rb, yb), v(fb, lb, yb)]))
        out["CHECKER"] = {k: squares}
        out.update(_CarMesh._liveries_more(profile, shape, v, kinds, top, band, wmax))
        return out

    @staticmethod
    def _liveries_more(profile, shape, v, kinds, top, band, wmax):
        """Pinstripe, side stripe, sash, hood, two-tone, hoops, arrow and flag."""
        out = {}
        L = shape["length"]
        upper = profile[1:-1]                  # the roof line from nose to tail

        def y_top(f):
            for (fa, ya, _), (fb, yb, _) in zip(upper, upper[1:]):
                if fb <= f <= fa or fa <= f <= fb:
                    u = (f - fa) / (fb - fa) if fb != fa else 0.0
                    return ya + (yb - ya) * u
            return upper[0][1] if f > upper[0][0] else upper[-1][1]

        def face_pt(k, u, lat):
            (f0, y0, _), (f1, y1, _) = profile[k], profile[k + 1]
            return v(f0 + (f1 - f0) * u, lat, y0 + (y1 - y0) * u)

        def full(k):
            (f0, y0, w0), (f1, y1, w1) = profile[k], profile[k + 1]
            return [v(f0, -w0, y0), v(f0, w0, y0), v(f1, w1, y1), v(f1, -w1, y1)]

        hood = kinds.index("hood")
        roof = kinds.index("roof")
        deck = kinds.index("deck")
        w_hood = min(profile[hood][2], profile[hood + 1][2])
        lat = wmax + 0.02
        out["PINSTRIPE"] = {k: [("d", band(k, -0.36, -0.30)), ("d", band(k, 0.30, 0.36))] for k in top}
        out["HOOD"] = {hood: [("d", full(hood))]}
        out["TWO-TONE"] = {roof: [("d", full(roof))], deck: [("d", full(deck))]}
        # a chevron on the bonnet, pointing forward
        arrow = [(0.12, 0.0), (0.5, 0.62), (0.68, 0.62), (0.32, 0.0), (0.68, -0.62), (0.5, -0.62)]
        out["ARROW"] = {hood: [("d", [face_pt(hood, u, la * w_hood * 0.85) for u, la in arrow])]}
        # a chequered band across the bonnet
        sq = []
        cols = 6
        for i in range(cols):
            for j in range(2):
                if (i + j) % 2:
                    continue
                la0 = -w_hood + 2 * w_hood * i / cols
                la1 = -w_hood + 2 * w_hood * (i + 1) / cols
                u0, u1 = 0.32 + j * 0.13, 0.45 + j * 0.13
                sq.append(("d", [face_pt(hood, u0, la0), face_pt(hood, u0, la1), face_pt(hood, u1, la1),
                                 face_pt(hood, u1, la0)]))
        out["FLAG"] = {hood: sq}
        # the side stripe follows the body line; the sash climbs diagonally across the doors
        # a straight stripe along the waist, running as far as the body is tall enough for it
        mid = [y_top(L * (0.6 - 1.2 * i / 10)) for i in range(11)]
        y_s = 0.30 + (min(mid) - 0.30) * 0.5
        fs = [L * (0.95 - 1.9 * i / 40) for i in range(41)]
        ok = [f for f in fs if y_top(f) >= y_s + 0.16]
        fa, fb = (max(ok), min(ok)) if ok else (L * 0.5, -L * 0.5)
        steps = [fa + (fb - fa) * i / 10 for i in range(11)]
        lo = [y_s] * len(steps)
        side_stripe = {}
        sash = {}
        hoops = {}
        c0, c1 = L * 0.42, -L * 0.05
        for sd in (-1, 1):
            pts = [v(f, sd * lat, y) for f, y in zip(steps, lo)]
            pts += [v(f, sd * lat, y + 0.1) for f, y in zip(reversed(steps), reversed(lo))]
            side_stripe[("side", sd)] = [("d", pts)]
            y1 = y_top(c1) - 0.06
            sash[("side", sd)] = [("d", [v(c0 + 0.26, sd * lat, 0.33), v(c0 - 0.26, sd * lat, 0.33),
                                         v(c1 - 0.26, sd * lat, y1), v(c1 + 0.26, sd * lat, y1)])]
            bands = []
            for fc in (L * 0.4, -L * 0.38):
                bands.append(("d", [v(fc - 0.2, sd * lat, 0.32), v(fc + 0.2, sd * lat, 0.32),
                                    v(fc + 0.2, sd * lat, y_top(fc + 0.2) - 0.02),
                                    v(fc - 0.2, sd * lat, y_top(fc - 0.2) - 0.02)]))
            hoops[("side", sd)] = bands
        out["SIDE STRIPE"] = side_stripe
        out["SASH"] = sash
        # hoops: bands across the top as well as down the sides
        for k in top:
            (f0, y0, _), (f1, y1, _) = profile[k], profile[k + 1]
            for fc in (L * 0.4, -L * 0.38):
                lo_f, hi_f = min(f0, f1), max(f0, f1)
                a, b = max(lo_f, fc - 0.2), min(hi_f, fc + 0.2)
                if b - a < 0.02 or f0 == f1:
                    continue
                ua, ub = (a - f0) / (f1 - f0), (b - f0) / (f1 - f0)
                w = max(profile[k][2], profile[k + 1][2])
                hoops.setdefault(k, []).append(("d", [face_pt(k, ua, -w), face_pt(k, ua, w), face_pt(k, ub, w),
                                                      face_pt(k, ub, -w)]))
        out["HOOPS"] = hoops
        return out


CAR_MESHES = {name: _CarMesh(shape) for name, shape in BODY_SHAPES.items()}




# ---------------------------------------------------------------- renderer
class Renderer:
    def __init__(self, screen, track, theme="ASPHALT", scenery=None, quality="HIGH"):
        self.screen = screen
        rnd = random.Random(7)
        self.mount_far = self._ridge(rnd, 0.035, 0.11, 36)
        self.mount_near = self._ridge(rnd, 0.012, 0.05, 60)
        self.stars = [(rnd.uniform(0, 2 * math.pi), rnd.uniform(0.02, 0.6) ** 0.8,
                       rnd.choice((60, 90, 130, 200, 255)), rnd.random() < 0.15) for _ in range(220)]
        self.clouds = [(rnd.uniform(0, 2 * math.pi), rnd.uniform(0.05, 0.22),
                        rnd.uniform(0.15, 0.5), rnd.uniform(2, 6)) for _ in range(9)]
        self.flakes = [[random.uniform(0, W), random.uniform(0, H), random.uniform(1, 3)]
                       for _ in range(220)]
        self.lights_state = None
        rnd2 = random.Random(23)
        self.mount_alps = self._ridge(rnd2, 0.03, 0.23, 30, sharp=True)
        self.skyline = [(rnd2.uniform(0, 1), rnd2.uniform(0.25, 1.0), rnd2.uniform(0.6, 2.2), rnd2.random())
                        for _ in range(260)]
        self.anim_t = 0.0          # seconds, for the things that move (turbines, waves, beams)
        self.live_text = None      # the stadium screen shows the race leader
        self.label_font = None
        self.label_cache = {}
        self.glows = {}
        self.theme_cache = OrderedDict()   # (theme, setting look) -> sky panorama / ground gradient
        self.pano_scaled = {}      # (theme, focal scale) -> panorama for split-screen lenses
        self.sprites = {}          # far-away bot car sprites + master plant sprites
        self.ghost_body = "COUPE"  # time-trial ghost: drawn with your body
        self.sprite_budget = 0
        self.plant_cache = {}      # scaled + fogged plant sprites
        self.puffs = {}            # soft smoke/dust/spray puffs by (radius, grey, alpha)
        self.puff_masks = {}
        self.q = QUALITY[quality]
        self.vignettes = {}
        self.set_track(track, scenery)
        self.set_theme(theme)

    @staticmethod
    def _ridge(rnd, lo, hi, knots, sharp=False):
        h = [rnd.uniform(lo, hi) for _ in range(knots)]
        out = []
        for deg in range(360):
            k, f = divmod(deg * knots / 360, 1)
            a, b = h[int(k) % knots], h[(int(k) + 1) % knots]
            if sharp:                      # peaks: straight-ish flanks meeting at a point
                f = f * f * (3 - 2 * f) * 0.35 + f * 0.65
            out.append(a + (b - a) * (0.5 - math.cos(f * math.pi) / 2)
                       + 0.004 * math.sin(deg * 1.7) + 0.002 * math.sin(deg * 5.3)
                       + (0.012 * abs(math.sin(deg * 0.9)) if sharp else 0.0))
        return out

    def set_viewport(self, base, rect=None):
        """Draw into `rect` of `base` (None = all of it)."""
        if rect is None or rect == base.get_rect():
            self.screen = base
            _set_dims(base.get_width(), base.get_height())
        else:
            self.screen = base.subsurface(rect)
            _set_dims(rect.w, rect.h)

    def set_quality(self, name):
        self.q = QUALITY[name]
        self._quality_arrays()

    def set_track(self, track, scenery=None):
        self.track = track
        self.scenery = scenery or Scenery(track)
        self.env = self.scenery.env
        self.style = ENV_STYLE[self.env]
        self._track_arrays()
        if hasattr(self, "theme_name"):          # the setting changes the ground and the horizon
            args = self.theme_args
            self.theme_name = None
            if args[0] == "mix":
                self.set_theme_mix(*args[1:])
            else:
                self.set_theme(args[1])

    def _track_arrays(self):
        """numpy copies of the track for the vectorised ground pass."""
        t, sc = self.track, self.scenery
        n = t.n
        self.a_cx = np.array([c[0] for c in t.center])
        self.a_cz = np.array([c[1] for c in t.center])
        self.a_rx = np.array([r[0] for r in t.right])
        self.a_rz = np.array([r[1] for r in t.right])
        i = np.arange(n)
        corner = np.array([c != 0 for c in sc.corner])
        self.k_corner = np.where(corner, 1, -1)
        self.k_curb_a = np.where(corner & ((i // 2) % 2 == 0), 1, -1)
        self.k_line = np.where(corner, -1, 1)
        self.k_dash = np.where(((i % 6) < 3) & (i > 2), 1, -1)
        self.k_all = np.ones(n, dtype=int)
        self.k_hdash = np.where((i % 9) < 3, 1, -1)       # highway lane lines: 12 m on, 24 off
        self.post_every = 8 if self.style.get("posts", True) else 0
        self._ground_profile()
        self._tver = getattr(t, "version", None)
        self._env_arrays()
        pl = sc.plants
        self.a_px = np.array([p[0] for p in pl]) if pl else np.zeros(0)
        self.a_pz = np.array([p[1] for p in pl]) if pl else np.zeros(0)
        # tyre walls: (blocks, 3 points, xz), colour index, midpoints
        if sc.barriers:
            self.bar_pts = np.array([b[0] for b in sc.barriers], dtype=float)
            self.bar_col = [b[1] for b in sc.barriers]
            self.bar_mid = self.bar_pts[:, 1, :]
        else:
            self.bar_pts = np.zeros((0, 3, 2))
            self.bar_col = []
            self.bar_mid = np.zeros((0, 2))
        self._quality_arrays()

    def _ground_profile(self):
        """Cross-section offsets (O) and the layers painted between them: a circuit's curbs,
        edge lines and centre dashes, or a highway's lanes."""
        t = self.track
        hw = t.width / 2
        marks = getattr(t, "markings", None)
        if not marks:
            self.ground_O = np.array([-hw - 9, -hw, -hw + 0.45, -hw + 0.75, -hw + 0.9, -0.16, 0.16,
                                      hw - 0.9, hw - 0.75, hw - 0.45, hw, hw + 9, -hw - 2.2, hw + 2.2])
            SHL, RL, LNL0, LNL1, CBL, DL, DR, CBR, LNR1, LNR0, RR, SHR, PL, PR = range(14)
            self.post_cols = (PL, PR)
            self.ground_layers = [
                ("verge", [(SHL, SHR)], None, None, 8, None),
                ("road", [(RL, RR)], None, None, 12, None),
                ("key", [(RL, CBL), (CBR, RR)], "k_corner", "curb_b", 12, 280),
                ("key", [(RL, CBL), (CBR, RR)], "k_curb_a", "curb_a", 12, 280),
                ("key", [(LNL0, LNL1), (LNR1, LNR0)], "k_line", "line", 12, 280),
                ("key", [(DL, DR)], "k_dash", "dash", 4, 200),
            ]
            return
        O = [-hw - 9, -hw, hw, hw + 9, -hw - 1.8, hw + 1.8]
        solid, dash, median = [], [], []
        for a, b, kind in marks:
            O += [a, b]
            span = (len(O) - 2, len(O) - 1)
            {"solid": solid, "dash": dash, "median": median}[kind].append(span)
        self.ground_O = np.array(O)
        self.post_cols = (4, 5)
        self.ground_layers = [
            ("verge", [(0, 3)], None, None, 8, None),
            ("road", [(1, 2)], None, None, 12, None),
            ("key", median, "k_all", blend(self.th["road"], (0, 0, 0), 0.2) if hasattr(self, "th")
             else (30, 30, 30), 12, 300),
            ("key", solid, "k_all", "line", 12, 300),
            ("key", dash, "k_hdash", "line", 4, 240),
        ]

    def refresh(self):
        """The highway grew (or dropped) road and scenery: rebuild what's derived from it."""
        t = self.track
        if getattr(t, "version", None) is not None and t.version != self._tver:
            self._track_arrays()
            self._road_colours()

    def _quality_arrays(self):
        # plants kept at this quality (deterministic subset, so trees don't shuffle)
        pl = self.scenery.plants
        keep = self.q["scenery"]
        self.a_pkeep = np.array([(k * 0.618034) % 1.0 < keep for k in range(len(pl))], dtype=bool)

    def _theme_dict(self, name):
        th = dict(THEMES[name])
        if self.style.get("city"):
            # streets and plazas instead of grass, pale pavements along the walls
            th["ground"] = blend(th["ground"], th["road"], 0.72)
            pave = blend(th["road"], (255, 255, 255), 0.07 if th["night"] else 0.16)
            th["shoulder"] = (pave, blend(pave, (0, 0, 0), 0.07))
        return th

    def _sky_for(self, name):
        """The prebuilt sky (panorama, ground gradient) of one surface, for this setting."""
        th = self._theme_dict(name)
        backdrop = self.style["backdrop"]
        key = (name, backdrop, th["ground"])
        built = self.theme_cache.get(key)
        if built is None:
            saved = getattr(self, "th", None)
            self.th = th
            try:
                built = self._build_theme(backdrop)
            finally:
                self.th = saved
            self.theme_cache[key] = built
            while len(self.theme_cache) > 9:       # a sky is ~8 MB: keep the recent ones
                old, _ = self.theme_cache.popitem(last=False)
                for k in [k for k in self.pano_scaled if k[0] == old]:
                    del self.pano_scaled[k]
        else:
            self.theme_cache.move_to_end(key)
        return key, built

    def set_theme(self, name):
        if self.theme_args_same(("pure", name)):
            return
        key, built = self._sky_for(name)
        self._use_theme(name, self._theme_dict(name), key, built, None)
        self.theme_args = ("pure", name)

    def theme_args_same(self, args):
        return getattr(self, "theme_args", None) == args and getattr(self, "theme_name", None) is not None \
            and getattr(self, "_theme_track", None) is self.track

    def set_theme_mix(self, a, b, u):
        """Part way from surface a to surface b (free roam's day, night and weather). Snapped to
        sixteenths, so caches only rebuild a few times per change."""
        step = int(round(clamp(u, 0.0, 1.0) * 16))
        if step == 0 or a == b:
            self.set_theme(a)
            return
        if step == 16:
            self.set_theme(b)
            return
        args = ("mix", a, b, step / 16)
        if self.theme_args_same(args):
            return
        q = step / 16
        ka, built_a = self._sky_for(a)
        kb, built_b = self._sky_for(b)
        th = blend_theme(self._theme_dict(a), self._theme_dict(b), q)
        self._use_theme(f"{a}>{b}@{step}", th, ka, built_a, (kb, built_b, q))
        self.theme_args = args
        # forget sprites from earlier steps of the blend
        keep = {a, b, self.theme_name}
        for cache, pos in ((self.sprites, None), (self.plant_cache, 0)):
            for k in [k for k in cache if self._sprite_theme(k, pos) not in keep]:
                del cache[k]

    @staticmethod
    def _sprite_theme(key, pos):
        if pos is None:
            return key[1] if key and key[0] == "plant" else (key[0] if key else None)
        return key[pos]

    def _use_theme(self, name, th, key, built, sky2):
        self.theme_name = name
        self._theme_track = self.track
        self.th = th
        self.theme_key = key
        self.sky2 = sky2
        if getattr(self.track, "markings", None):
            self._ground_profile()                # the median colour follows the surface
        self.fog_cache = {}
        self.draw_dist = self.th["fog_end"]
        self.pano, self.pano_above, self.ground_grad = built
        self._road_colours()
        self._env_colours()

    def _road_colours(self):
        """Per-sample road/shoulder colours as palette ids (subtle banding, floodlit pools)."""
        th, sc = self.th, self.scenery
        n = self.track.n
        pal, ids = [], {}

        def pid(col):
            if col not in ids:
                ids[col] = len(pal)
                pal.append(col)
            return ids[col]

        road, shoulder = [], []
        for i in range(n):
            base = th["road"] if (i // 3) % 2 == 0 else th["road_alt"]
            sh = th["shoulder"][(i // 4) % 2]
            if th["lamps"] and sc.lit[i] > 0:
                base = blend(base, (100, 100, 100), sc.lit[i] * 0.55)
                sh = blend(sh, (40, 40, 40), sc.lit[i] * 0.6)
            road.append(pid(base))
            shoulder.append(-1 if sh == th["ground"] else pid(sh))
        self.palette = pal
        self.k_road = np.array(road)
        self.k_shoulder = np.array(shoulder)
        self.road_plain = pid(th["road"])
        self.palette = pal

    # ----------------------------------------------------------- theme assets
    def _build_theme(self, backdrop="mountains"):
        """Pre-render the whole 360 degree sky (gradient, stars, sun/moon, clouds, the horizon:
        mountains, hills, alps, a city skyline or the open sea) into one panorama strip; each
        frame just blits the visible slice."""
        th = self.th
        f0 = FOCAL
        pw = int(round(2 * math.pi * f0))
        above = 360                          # rows above the horizon line
        ph = above + 4
        pano = pygame.Surface((pw, ph))
        for y in range(ph):
            t = clamp((y - (above - 220)) / 220.0, 0, 1) ** 2.4     # haze over the last 220 rows
            pygame.draw.line(pano, blend(th["sky_top"], th["haze"], t), (0, y), (pw, y))
        hz = above

        def px(az):
            return ((-az) % (2 * math.pi)) * f0

        def wrap_draw(fn, x, margin):
            fn(x)
            if x < margin:
                fn(x + pw)
            if x > pw - margin:
                fn(x - pw)

        if th["stars"]:
            for az, el, b, big in self.stars:
                y = hz - math.tan(el) * f0
                if 0 <= y < hz - 6:
                    wrap_draw(lambda x: pygame.draw.circle(pano, (b, b, b), (x, y), 1.5 if big else 0.8), px(az), 4)
        sun = th["sun"]
        sea_az = -math.pi / 2                  # the coast: open water to the south (-z)
        if sun:
            sx = px(sea_az + 0.22 if backdrop == "coast" else 0.9)
            if sun == "striped":
                def draw_sun(x):
                    r, cy = 74, hz - 34
                    pygame.draw.circle(pano, (205, 205, 205), (x, cy), r)
                    for k in range(6):
                        pygame.draw.rect(pano, blend(th["sky_top"], th["haze"], 0.88),
                                         (x - r - 2, cy + 6 + k * 11, 2 * r + 4, 2 + k * 1.4))
            elif sun == "hazy":
                def draw_sun(x):
                    for rr, c in ((120, 112), (90, 124), (62, 140), (44, 178)):
                        pygame.draw.circle(pano, (c, c, c), (x, hz - 70), rr)
            elif sun == "bright":
                def draw_sun(x):
                    cy = hz - 250
                    sky = blend(th["sky_top"], th["haze"], 0.28)
                    for k in range(24):                       # soft glare round the disc
                        u = k / 23
                        pygame.draw.circle(pano, blend(sky, (255, 255, 255), 0.04 + 0.7 * u ** 2.2),
                                           (x, cy), int(170 - 136 * u))
                    pygame.draw.circle(pano, (255, 255, 255), (x, cy), 30)
            else:
                def draw_sun(x):
                    cy = hz - 210
                    pygame.draw.circle(pano, (34, 34, 34), (x, cy), 46)
                    pygame.draw.circle(pano, (225, 225, 225), (x, cy), 30)
                    for ox, oy, rr in ((-9, -6, 6), (8, 7, 4), (5, -12, 3), (-4, 12, 3)):
                        pygame.draw.circle(pano, (190, 190, 190), (x + ox, cy + oy), rr)
            wrap_draw(draw_sun, sx, 130)
        if th["clouds"]:
            col = th.get("cloud") or blend(th["sky_top"], th["haze"], 0.75)
            for az, el, ln, thk in self.clouds:
                y = hz - math.tan(el) * f0
                wpx = ln * f0

                if th.get("cloud"):
                    thk *= 3.2                                # fair-weather clouds are puffier

                def draw_cloud(x, y=y, wpx=wpx, thk=thk):
                    pygame.draw.ellipse(pano, col, (x - wpx / 2, y - thk / 2, wpx, thk))
                    pygame.draw.ellipse(pano, col, (x - wpx / 4, y - thk * 1.2, wpx / 2, thk))
                wrap_draw(draw_cloud, px(az), 600)
        def mask(deg):
            if backdrop != "coast":
                return 1.0
            d = abs((math.radians(deg) - sea_az + math.pi) % (2 * math.pi) - math.pi)
            u = clamp((d - 1.05) / 0.6, 0.0, 1.0)            # flat sea horizon, hills inland
            return u * u * (3 - 2 * u)

        far = self.mount_alps if backdrop == "alps" else self.mount_far
        k_far, k_near = {"hills": (0.42, 0.36), "skyline": (0.3, 0.22), "alps": (1.0, 0.9)}.get(backdrop, (1.0, 1.0))
        for ridge, kk, fill, line, snowy in ((far, k_far, th["mount_far"], th["mount_line"], backdrop == "alps"),
                                             (self.mount_near, k_near, th["mount_near"],
                                              blend(th["mount_line"], th["mount_near"], 0.5), False)):
            pts = []
            for k in range(0, 721):
                az = -k * math.pi / 360          # px() increases as az decreases
                deg = math.degrees(az) % 360
                h0, h1 = ridge[int(deg) % 360], ridge[(int(deg) + 1) % 360]
                pts.append((k * pw / 720, hz - (h0 + (h1 - h0) * (deg % 1)) * f0 * kk * mask(deg)))
            pygame.draw.polygon(pano, fill, pts + [(pw, ph), (0, ph)])
            if snowy:                            # snow caps on the high peaks
                line_y = hz - 0.16 * f0
                caps = [(x, min(y, line_y)) for x, y in pts]
                cap_col = blend(fill, (255, 255, 255), 0.18 if th["night"] else 0.42)
                pygame.draw.polygon(pano, cap_col, caps + [(pw, line_y), (0, line_y)])
            pygame.draw.aalines(pano, line, False, pts)
        if backdrop == "skyline":
            self._draw_skyline(pano, pw, hz, f0)
        ground = pygame.Surface((FULL_W, 160))
        for y in range(160):
            t = clamp(y / 150.0, 0, 1) ** 0.6
            pygame.draw.line(ground, blend(th["haze"], th["ground"], t), (0, y), (FULL_W, y))
        return pano, above, ground

    def _draw_skyline(self, pano, pw, hz, f0):
        """A city all round the horizon: two layers of towers, lit windows after dark."""
        th = self.th
        lit = th["night"] or th["sun"] == "striped" or th.get("rain")
        rnd = random.Random(5)
        for layer, (tint, hk) in enumerate(((0.55, 0.75), (0.2, 1.0))):
            col = blend(th["mount_near"], th["haze"], tint) if not th["night"] else blend((6, 6, 6), th["haze"], tint)
            x = 0.0
            while x < pw:
                w = rnd.uniform(18, 64) * (1.3 if layer == 0 else 1.0)
                cluster = 0.55 + 0.45 * math.sin(x / pw * 2 * math.pi * 3 + layer * 1.7)
                h = (rnd.uniform(14, 60) + rnd.random() ** 3 * 110 * cluster) * hk
                r = pygame.Rect(int(x), int(hz - h), int(w) + 1, int(h) + 2)
                pygame.draw.rect(pano, col, r)
                if rnd.random() < 0.25:
                    pygame.draw.rect(pano, col, (r.x + w * 0.3, r.y - 8, w * 0.4, 9))
                if h > 95 and rnd.random() < 0.5:
                    pygame.draw.line(pano, col, (r.centerx, r.y - 4), (r.centerx, r.y - 26), 2)
                if layer == 1 and lit:
                    wc = (200, 200, 200) if th["night"] else blend(col, (255, 255, 255), 0.35)
                    for wy in range(r.y + 4, r.bottom - 3, 5):
                        for wx in range(r.x + 3, r.right - 2, 5):
                            if rnd.random() < 0.16:
                                pano.set_at((wx, wy), wc)
                                pano.set_at((wx + 1, wy), wc)
                x += w + rnd.uniform(0, 6)

    def vignette(self):
        """Corner vignette (exactly white outside the corners, so only corners are blitted)."""
        strength = 0.3 if (self.th["night"] or self.th["sky_top"][0] < 60) else 0.18
        v = self.vignettes.get((strength, W, H))
        if v is None:
            cw, ch = int(W * 0.25), int(H * 0.32)
            xs = np.clip((np.arange(cw)[::-1] + 0.5) / cw, 0, 1)        # 1 at the screen edge
            ys = np.clip((np.arange(ch)[::-1] + 0.5) / ch, 0, 1)
            sx = xs * xs * (3 - 2 * xs)
            sy = ys * ys * (3 - 2 * ys)
            m = 1 - strength * (sx[:, None] * sy[None, :]) ** 0.8
            arr = np.repeat((np.clip(m, 0, 1) * 255).astype(np.uint8)[:, :, None], 3, axis=2)
            tl = pygame.surfarray.make_surface(arr)
            v = self.vignettes[(strength, W, H)] = [
                (tl, (0, 0)),
                (pygame.transform.flip(tl, True, False), (W - cw, 0)),
                (pygame.transform.flip(tl, False, True), (0, H - ch)),
                (pygame.transform.flip(tl, True, True), (W - cw, H - ch)),
            ]
        return v

    def fog(self, color, depth):
        key = (color, int(depth) >> 3)
        out = self.fog_cache.get(key)
        if out is None:
            th = self.th
            t = clamp(((key[1] << 3) - th["fog_start"]) / (th["fog_end"] - th["fog_start"]), 0.0, 1.0)
            out = self.fog_cache[key] = blend(color, th["haze"], t * t * (3 - 2 * t))
        return out

    # ----------------------------------------------------------- sky
    def _pano_for(self, focal, theme_key=None, pano=None, above=None):
        """The sky panorama at this focal length (split screen side by side uses a wider lens)."""
        theme_key = theme_key or self.theme_key
        pano = pano or self.pano
        above = above or self.pano_above
        k = round(focal / FOCAL, 2)
        if k == 1.0:
            return pano, above, FOCAL
        key = (theme_key, k)
        hit = self.pano_scaled.get(key)
        if hit is None:
            pw, ph = pano.get_size()
            img = pygame.transform.smoothscale(pano, (int(pw * k), int(ph * k)))
            hit = self.pano_scaled[key] = (img, int(above * k), FOCAL * k)
        return hit

    def draw_sky(self, cam):
        self._draw_sky(cam, self.theme_key, self.pano, self.pano_above, self.ground_grad, None)
        if self.sky2:                          # mid-change: the next sky fades in over this one
            key, (pano, above, grad), q = self.sky2
            self._draw_sky(cam, key, pano, above, grad, int(q * 255))

    def _draw_sky(self, cam, theme_key, pano0, above0, grad0, alpha):
        s = self.screen
        hz = int(cam.horizon)
        pano, above, pf = self._pano_for(cam.base_focal, theme_key, pano0, above0)
        if alpha is not None:
            pano.set_alpha(alpha)
        pw = pano.get_width()
        # cylindrical panorama: azimuth maps linearly to x
        off = (W / 2 + cam.yaw * pf) % pw
        c0 = int((-off) % pw)
        top = hz - above
        h = pano.get_height()
        if c0 + W <= pw:
            s.blit(pano, (0, top), (c0, 0, W, h))
        else:
            first = pw - c0
            s.blit(pano, (0, top), (c0, 0, first, h))
            s.blit(pano, (first, top), (0, 0, W - first, h))
        if top > 0 and alpha is None:
            s.fill(self.th["sky_top"], (0, 0, W, top))
        k = pf / FOCAL
        grad = grad0
        if k > 1.01 or W > FULL_W:              # a hi-res photo: the gradient scaled to match
            key = ("grad", theme_key, W, round(k, 2))
            grad = self.pano_scaled.get(key)
            if grad is None:
                grad = self.pano_scaled[key] = pygame.transform.smoothscale(
                    grad0, (max(W, FULL_W), int(160 * k)))
        if alpha is not None:
            grad.set_alpha(alpha)
        s.blit(grad, (0, hz))
        if alpha is not None:
            pano.set_alpha(None)
            grad.set_alpha(None)
            return
        gh = grad.get_height()
        if hz + gh < H:
            s.fill(self.th["ground"], (0, hz + gh, W, H - hz - gh))

    # ----------------------------------------------------------- scene
    def draw_scene(self, cam, cars, skids, particles=None, hidden=None, ghost=None,
                   headlights=None, lights_state=None):
        self.refresh()
        self.lights_state = lights_state
        self.sprite_budget = self.SPRITE_BUDGET
        s = self.screen
        th = self.th
        q = self.q
        dd = self.draw_dist * q["draw"]
        self.draw_sky(cam)

        self.beams = []
        self.draw_decals(cam, dd)
        posts = self.draw_ground(cam, dd)

        # decals: start line checker + grid boxes
        to_cam, project = cam.to_cam, cam.project
        cx0, cy0, cz0 = cam.x, cam.y, cam.z
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        t = self.track
        sc = self.scenery
        c0 = t.center[0]
        if sc.gantry is not None and abs(c0[0] - cx0) < dd and abs(c0[1] - cz0) < dd:
            for k in (0, 1):
                for color, quad in self.start_line(cam, k):
                    cq = clip_poly(quad)
                    if len(cq) >= 3:
                        fillpoly(s, self.fog(color, cq[0][2]), [project(p) for p in cq])
            if th["line"] or th["dash"]:
                gm = th["line"] or th["dash"]
                for quad in sc.grid_marks:
                    cq = clip_poly([to_cam(x, 0.01, z) for x, z in quad])
                    if len(cq) >= 3:
                        fillpoly(s, self.fog(gm, cq[0][2]), [project(p) for p in cq])

        self.draw_skids(cam, skids)
        self.draw_low(cam, dd)

        # headlights light the ground (and the skid marks on it), not the cars
        if headlights:
            self.draw_headlights(cam, headlights if q["bot_beams"] else
                                 [c for c in headlights if c.is_player])

        # ------------------------------------------------ 3D objects, depth sorted
        objs = posts

        def depth_of(x, z):
            dx, dz = x - cx0, z - cz0
            return (dx * ca + dz * sa) * cp + cy0 * sp

        self.draw_barriers(cam, min(dd, 170))
        # plants: vectorised visibility test, then draw only the survivors
        if len(self.a_px):
            dx = self.a_px - cx0
            dz = self.a_pz - cz0
            dep = (dx * ca + dz * sa) * cp + cy0 * sp
            ok = self.a_pkeep & (np.abs(dx) < dd) & (np.abs(dz) < dd) & (dep > 2) & (dep < dd)
            plants = sc.plants
            for i, d in zip(np.flatnonzero(ok).tolist(), dep[ok].tolist()):
                objs.append((d, 2, plants[i]))
        if th["lamps"] or sc.lamp_style == "street":
            for lp in sc.lamps:
                if abs(lp[0] - cx0) < 400 and abs(lp[1] - cz0) < 400:
                    d = depth_of(lp[0], lp[1])
                    if 1 < d < 400:
                        objs.append((d, 3, lp))
        gc0 = t.center[sc.gantry or 0]
        if sc.gantry is not None and abs(gc0[0] - cx0) < dd and abs(gc0[1] - cz0) < dd:
            d = depth_of(*gc0)
            if -6 < d < dd:
                objs.append((d, 4, None))
        half_fov = W / 2 / cam.focal * 1.1
        if len(self.stand_mid):
            m = self.stand_mid
            dx, dz = m[:, 0] - cx0, m[:, 1] - cz0
            dep = (dx * ca + dz * sa) * cp + cy0 * sp
            ok = (np.abs(dx) < dd) & (np.abs(dz) < dd) & (dep > -12) & (dep < dd)
            for k, d in zip(np.flatnonzero(ok).tolist(), dep[ok].tolist()):
                objs.append((d, 5, k))
        if len(self.box_mid):
            m = self.box_mid
            dx, dz = m[:, 0] - cx0, m[:, 1] - cz0
            r = m[:, 2]
            fw = dx * ca + dz * sa
            dep = fw * cp + cy0 * sp
            side_ = np.abs(dx * sa - dz * ca)
            reach = dd * 1.25 + r
            ok = ((np.abs(dx) < reach) & (np.abs(dz) < reach) & (dep > -r) & (dep - r < dd * 1.25)
                  & (side_ < np.maximum(fw, 0) * half_fov + r + 12))
            sel = np.flatnonzero(ok)
            if len(sel):
                self._prep_boxes(cam, sel, dep[sel])
            bb = self.box_bias
            for k, d in zip(sel.tolist(), dep[sel].tolist()):
                objs.append((d + bb[k], 9, k))
        if len(self.wall_mid):
            m = self.wall_mid
            dx, dz = m[:, 0] - cx0, m[:, 1] - cz0
            fw = dx * ca + dz * sa
            dep = fw * cp + cy0 * sp
            ok = ((np.abs(dx) < dd) & (np.abs(dz) < dd) & (dep > -6) & (dep < dd)
                  & (np.abs(dx * sa - dz * ca) < np.maximum(fw, 0) * half_fov + 10))
            bias = self.wall_bias
            sel = np.flatnonzero(ok)
            if len(sel):
                self._prep_walls(cam, sel)
            for k, d in zip(sel.tolist(), dep[sel].tolist()):
                objs.append((d + bias[k], 10, k))   # edge walls draw just before a car alongside
        if len(self.prop_xz):
            m = self.prop_xz
            dx, dz = m[:, 0] - cx0, m[:, 1] - cz0
            dep = (dx * ca + dz * sa) * cp + cy0 * sp
            lim = dd * 2.2
            ok = (np.abs(dx) < lim) & (np.abs(dz) < lim) & (dep > 2) & (dep < lim)
            for k, d in zip(np.flatnonzero(ok).tolist(), dep[ok].tolist()):
                objs.append((d, 11, k))
        for car in cars:
            if car is hidden:
                continue
            d = depth_of(car.x, car.z)
            if -5 < d < dd:
                objs.append((d, 6, car))
        if ghost is not None:
            d = depth_of(ghost[0], ghost[1])
            if -5 < d < dd:
                # slight bias so an overlapping ghost outline draws over your car
                objs.append((d - 0.6, 7, ghost))
        if particles is not None:
            for p in particles.items:
                cc = to_cam(p[0], p[1], p[2])
                if 3.0 < cc[2] < 110:
                    objs.append((cc[2], 8, (cc, p)))

        objs.sort(key=lambda o: -o[0])
        line = pygame.draw.line
        for depth, kind, data in objs:
            if kind == 0:                    # delineator post (pre-projected)
                bx, by, tx, ty, wpx = data
                line(s, self.fog((215, 215, 215), depth), (bx, by), (tx, ty), wpx)
                if wpx >= 2:
                    line(s, self.fog((20, 20, 20), depth), (bx, by + (ty - by) * 0.75),
                         (bx, by + (ty - by) * 0.88), wpx)
            elif kind == 1:
                self.draw_barrier(cam, data)
            elif kind == 2:
                self.draw_plant(cam, data, depth)
            elif kind == 3:
                self.draw_lamp(cam, data, depth)
            elif kind == 4:
                self.draw_gantry(cam)
            elif kind == 5:
                self.draw_stand(cam, data, depth)
            elif kind == 6:
                self.draw_car(cam, data)
            elif kind == 7:
                self.draw_car(cam, None, ghost=data)
            elif kind == 9:
                self.draw_box(cam, data, depth)
            elif kind == 10:
                self.draw_wall(cam, data, depth)
            elif kind == 11:
                self.draw_prop(cam, data, depth)
            else:
                self.draw_particle(cam, *data)
        self.draw_beams()

    # ----------------------------------------------------------- ground (vectorised)
    def draw_ground(self, cam, dd):
        """Shoulders, road, curbs, lines and dashes for every visible track sample.

        All the per-sample maths (camera transform, 14 cross-section offsets, projection)
        is one numpy pass; polygons are then cut from flat lists. Ground layers need no
        depth sorting: on a flat world two ground polygons only overlap on screen where
        they overlap on the ground, so each layer is drawn as long same-colour strips.
        Returns the projected delineator posts for the object pass."""
        s = self.screen
        th = self.th
        q = self.q
        t = self.track
        n = t.n
        hw = t.width / 2
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        cy = cam.y
        focal = cam.focal
        hW, hH = W / 2, H / 2

        dx = self.a_cx - cam.x
        dz = self.a_cz - cam.z
        fwd = dx * ca + dz * sa
        side = dx * sa - dz * ca
        # inside the draw box, not behind us, and inside the horizontal field of view
        # (widened by the verge width), then dilated by a sample so strips reach the edges
        vis = ((np.abs(dx) < dd) & (np.abs(dz) < dd) & (fwd > -(hw + 14))
               & (np.abs(side) < np.maximum(fwd, 0) * (W / 2 / focal) * 1.08 + hw + 14))
        vis = vis | np.roll(vis, 1) | np.roll(vis, -1)
        idx = np.flatnonzero(vis)
        if len(idx) < 2:
            return []

        # contiguous runs of visible samples (joined across the lap seam)
        runs = np.split(idx, np.flatnonzero(np.diff(idx) != 1) + 1)
        if len(runs) > 1 and runs[0][0] == 0 and runs[-1][-1] == n - 1:
            runs[0] = np.concatenate([runs.pop(), runs[0]])

        # offsets across the road, and what's painted between them
        O = self.ground_O
        PL, PR = self.post_cols

        lod = q["lod"]
        l1, l2, l3 = 50 * lod, 110 * lod, 200 * lod
        fog_start = th["fog_start"]
        fog = self.fog
        pal = self.palette
        draw_poly = fillpoly
        posts = []
        line, dash = th["line"], th["dash"]

        for run in runs:
            if len(run) < 2:
                continue
            # camera space for this run
            f = fwd[run]
            rg = dx[run] * sa - dz[run] * ca
            cu = f * sp - cy * cp
            cd = f * cp + cy * sp
            # level of detail: keep every 1st/2nd/4th/8th sample with distance
            stride = np.where(cd < l1, 1, np.where(cd < l2, 2, np.where(cd < l3, 4, 8)))
            keep = (run % stride) == 0
            keep[0] = keep[-1] = True
            seq = run[keep]
            f, rg, cu, cd = f[keep], rg[keep], cu[keep], cd[keep]
            rx, rz = self.a_rx[seq], self.a_rz[seq]
            rf = rx * ca + rz * sa
            X = rg[:, None] + (rx * sa - rz * ca)[:, None] * O[None, :]
            Y = cu[:, None] + (rf * sp)[:, None] * O[None, :]
            D = cd[:, None] + (rf * cp)[:, None] * O[None, :]
            Ds = np.maximum(D, NEAR)
            SX = (hW + X / Ds * focal).T.tolist()
            SY = (hH - Y / Ds * focal).T.tolist()
            nearO = (D < NEAR).T.tolist()          # per offset: is this point behind the near plane
            any_near = bool((D < NEAR).any())
            if any_near:
                XL, YL, DL_ = X.T.tolist(), Y.T.tolist(), D.T.tolist()
            dl = cd.tolist()
            m = len(seq)
            seql = seq.tolist()

            def strip(a0, a1, oL, oR, col):
                """Polygon over samples a0..a1 between cross-section offsets oL and oR."""
                dm = dl[(a0 + a1) >> 1]
                if dm > dd:
                    return
                if any_near and (any(nearO[oL][a0:a1 + 1]) or any(nearO[oR][a0:a1 + 1])):
                    # touches the near plane: clip in camera space
                    xl, yl, zl, xr, yr, zr = XL[oL], YL[oL], DL_[oL], XL[oR], YL[oR], DL_[oR]
                    poly = [(xl[k], yl[k], zl[k]) for k in range(a0, a1 + 1)]
                    poly += [(xr[k], yr[k], zr[k]) for k in range(a1, a0 - 1, -1)]
                    poly = clip_poly(poly)
                    if len(poly) < 3:
                        return
                    pts = [(hW + x / d * focal, hH - y / d * focal) for x, y, d in poly]
                else:
                    xl, yl, xr, yr = SX[oL], SY[oL], SX[oR], SY[oR]
                    pts = list(zip(xl[a0:a1 + 1], yl[a0:a1 + 1]))
                    pts += list(zip(xr[a1:a0 - 1 if a0 else None:-1], yr[a1:a0 - 1 if a0 else None:-1]))
                draw_poly(s, fog(col, dm) if dm > fog_start else col, pts)

            def groups(keys, maxlen, limit=None):
                """(key, a0, a1) runs of equal key over segments, split every maxlen."""
                k = keys[:-1] if len(keys) == m else keys
                if limit is not None:
                    k = np.where(cd[:-1] < limit, k, -1)
                if len(k) == 0:
                    return []
                chg = (np.flatnonzero(k[1:] != k[:-1]) + 1).tolist()
                starts = [0] + chg
                ends = chg + [len(k)]
                vals = k[starts].tolist()
                out = []
                for s0, e0, v in zip(starts, ends, vals):
                    if v < 0:
                        continue
                    while s0 < e0:
                        e = min(e0, s0 + maxlen)
                        out.append((v, s0, e))
                        s0 = e
                return out

            for kind, spans, keyname, col, maxlen, limit in self.ground_layers:
                if kind == "verge":
                    # verge stripes: one full-width polygon per stripe (the road covers the middle)
                    if q["stripes"]:
                        (oL, oR), = spans
                        for v, a0, a1 in groups(self.k_shoulder[seq], 8, 220 * lod):
                            strip(a0, a1, oL, oR, pal[v])
                elif kind == "road":
                    # road surface; banding only up close
                    (oL, oR), = spans
                    road_keys = np.where(cd < 170, self.k_road[seq], self.road_plain)
                    for v, a0, a1 in groups(road_keys, 12):
                        strip(a0, a1, oL, oR, pal[v])
                else:
                    # curbs, lines, dashes: wherever their per-sample key is on
                    c = th.get(col) if isinstance(col, str) else col
                    if not c:
                        continue
                    for _, a0, a1 in groups(getattr(self, keyname)[seq], maxlen, limit):
                        for oL, oR in spans:
                            strip(a0, a1, oL, oR, c)

            # delineator posts: base already projected; top = base + world-up in camera space
            uy, ud = 1.1 * cp, -1.1 * sp
            for k in range(m):
                i = seql[k]
                d = dl[k]
                if not self.post_every or i % self.post_every or not (NEAR + 1 < d < dd * 0.7):
                    continue
                for o in (PL, PR):
                    dz_ = D[k, o]
                    dt = dz_ + ud
                    if dz_ < NEAR + 0.5 or dt < NEAR:
                        continue
                    bx, by = SX[o][k], SY[o][k]
                    tx = hW + X[k, o] / dt * focal
                    ty = hH - (Y[k, o] + uy) / dt * focal
                    posts.append((d, 0, (bx, by, tx, ty, max(1, int(0.18 * focal / dz_)))))
        return posts

    def draw_skids(self, cam, skids):
        a = skids.view()
        if not len(a):
            return
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        dx0, dz0 = a[:, 0] - cam.x, a[:, 1] - cam.z
        dx1, dz1 = a[:, 2] - cam.x, a[:, 3] - cam.z
        f0 = dx0 * ca + dz0 * sa
        f1 = dx1 * ca + dz1 * sa
        d0 = f0 * cp + cam.y * sp
        d1 = f1 * cp + cam.y * sp
        ok = (d0 > NEAR) & (d1 > NEAR) & (d0 < 200) & (np.abs(dx0) < 200) & (np.abs(dz0) < 200)
        if not ok.any():
            return
        focal = cam.focal
        hW, hH = W / 2, H / 2
        u0 = f0[ok] * sp - cam.y * cp
        u1 = f1[ok] * sp - cam.y * cp
        x0 = hW + (dx0[ok] * sa - dz0[ok] * ca) / d0[ok] * focal
        x1 = hW + (dx1[ok] * sa - dz1[ok] * ca) / d1[ok] * focal
        y0 = hH - u0 / d0[ok] * focal
        y1 = hH - u1 / d1[ok] * focal
        skid = self.th["skid"]
        s = self.screen
        line = pygame.draw.line
        fog = self.fog
        for xa, ya, xb, yb, d in zip(x0.tolist(), y0.tolist(), x1.tolist(), y1.tolist(), d0[ok].tolist()):
            line(s, fog(skid, d), (xa, ya), (xb, yb), 2)

    # ----------------------------------------------------------- scenery pieces
    def draw_post(self, cam, data, depth):
        i, sgn = data
        t = self.track
        c, r = t.center[i], t.right[i]
        off = (t.width / 2 + 2.2) * sgn
        x, z = c[0] + r[0] * off, c[1] + r[1] * off
        a, b = cam.to_cam(x, 0, z), cam.to_cam(x, 1.1, z)
        if a[2] < NEAR:
            return
        pa, pb = cam.project(a), cam.project(b)
        wpx = max(1, int(0.18 * cam.focal / depth))
        col = self.fog((215, 215, 215), depth)
        pygame.draw.line(self.screen, col, pa, pb, wpx)
        if wpx >= 2:
            mid = (pa[0], pa[1] + (pb[1] - pa[1]) * 0.75)
            pygame.draw.line(self.screen, self.fog((20, 20, 20), depth), mid,
                             (pa[0], pa[1] + (pb[1] - pa[1]) * 0.88), wpx)

    def draw_barriers(self, cam, lim):
        """All visible tyre-wall blocks in one numpy pass. They sit off the racing line, so
        drawing them before the depth-sorted objects is safe (cars are in front of them)."""
        if not len(self.bar_pts):
            return
        P = self.bar_pts
        mid = self.bar_mid
        mdx, mdz = mid[:, 0] - cam.x, mid[:, 1] - cam.z
        md = (mdx * cam.ca + mdz * cam.sa) * cam.cp + cam.y * cam.sp
        ok = (np.abs(mdx) < lim) & (np.abs(mdz) < lim) & (md > -4) & (md < lim)
        if not ok.any():
            return
        sel = np.flatnonzero(ok)
        dx = P[sel, :, 0] - cam.x
        dz = P[sel, :, 1] - cam.z
        f = dx * cam.ca + dz * cam.sa
        X = dx * cam.sa - dz * cam.ca
        Yb = f * cam.sp - cam.y * cam.cp
        Db = f * cam.cp + cam.y * cam.sp
        rail = self.scenery.barrier_style == "rail"
        if rail:                            # steel guard rail: a band on posts
            lo_, hgt = 0.42, 0.36
            Yb, Db = Yb + lo_ * cam.cp, Db - lo_ * cam.sp
        else:
            hgt = 0.95
        Yt, Dt = Yb + hgt * cam.cp, Db - hgt * cam.sp
        focal = cam.focal
        hW, hH = W / 2, H / 2
        order = np.argsort(-md[sel])                 # far first among themselves
        Xl, Ybl, Dbl, Ytl, Dtl = X.tolist(), Yb.tolist(), Db.tolist(), Yt.tolist(), Dt.tolist()
        mdl = md[sel].tolist()
        cols = self.th["barrier"]
        fog = self.fog
        s = self.screen
        for j in order.tolist():
            xs, yb, db, yt, dt = Xl[j], Ybl[j], Dbl[j], Ytl[j], Dtl[j]
            d = mdl[j]
            col = fog(self.metal if rail else cols[self.bar_col[sel[j]]], d)
            if rail and d < 90 and db[0] > NEAR + 0.5:        # a post under the rail
                bx = hW + xs[0] / db[0] * focal
                gy = hH - (yb[0] - (0.42 * cam.cp)) / (db[0] + 0.42 * cam.sp) * focal
                pygame.draw.line(s, fog(blend(self.metal, (0, 0, 0), 0.4), d), (bx, gy),
                                 (bx, hH - yt[0] / dt[0] * focal), max(1, int(0.12 * focal / db[0])))
            if min(db) < NEAR or min(dt) < NEAR:
                poly = [(xs[i], yb[i], db[i]) for i in range(3)] + [(xs[i], yt[i], dt[i]) for i in (2, 1, 0)]
                poly = clip_poly(poly)
                if len(poly) < 3:
                    continue
                pts = [(hW + x / z * focal, hH - y / z * focal) for x, y, z in poly]
            else:
                pts = [(hW + xs[i] / db[i] * focal, hH - yb[i] / db[i] * focal) for i in range(3)]
                top = [(hW + xs[i] / dt[i] * focal, hH - yt[i] / dt[i] * focal) for i in (2, 1, 0)]
                pts += top
                if d < 60:
                    fillpoly(s, col, pts)
                    pygame.draw.lines(s, fog((0, 0, 0), d), False, top, 1)
                    continue
            fillpoly(s, col, pts)

    def draw_barrier(self, cam, b):
        pts, ci = b[0], b[1]
        hgt = 0.95
        bottom = [cam.to_cam(x, 0, z) for x, z in pts]
        # a world-up offset is a fixed vector in camera space
        uy, uz = hgt * cam.cp, -hgt * cam.sp
        top = [(p[0], p[1] + uy, p[2] + uz) for p in bottom]
        poly = bottom + top[::-1]
        d = sum(p[2] for p in bottom) / len(bottom)
        if min(p[2] for p in poly) < NEAR:
            poly = clip_poly(poly)
            if len(poly) < 3:
                return
        fillpoly(self.screen, self.fog(self.th["barrier"][ci], d), [cam.project(p) for p in poly])
        if d < 60:
            for a, c in zip(top, top[1:]):
                ln = clip_line(a, c)
                if ln:
                    pygame.draw.line(self.screen, self.fog((0, 0, 0), d), cam.project(ln[0]), cam.project(ln[1]), 1)

    # ----------------------------------------------------------- plants (cached sprites)
    PLANT_REF = 24.0           # pixels per world unit in the master plant sprites
    PLANT_BOX = {"pine": (5.6, 9.2), "pine_snow": (5.6, 9.2), "round": (7.6, 7.6),
                 "rock": (4.8, 1.8), "dead": (5.6, 7.8), "palm": (12.0, 12.0), "bush": (5.4, 3.0),
                 "umbrella": (4.4, 3.8), "lifeguard": (5.6, 7.6), "bale": (2.8, 1.9), "silo": (6.2, 17.5),
                 "cliff0": (16.0, 10.6), "cliff1": (16.0, 10.6), "cliff2": (16.0, 10.6),
                 "cactus": (4.2, 6.6)}   # width, height

    def _plant_kind(self, var, kind=None):
        th = self.th
        if kind is None:                     # the surface decides (the open-country tracks)
            flora = th["flora"]
            if flora == "rock":
                return "rock" if var < 0.7 else "dead"
            if flora == "pine_snow":
                return "pine_snow"
            return "pine" if var < 0.6 else "round"
        if kind == "cliff":
            return f"cliff{int(var * 3) % 3}"
        if th["snow"]:
            return {"pine": "pine_snow", "round": "dead", "bush": "rock"}.get(kind, kind)
        return kind

    def _plant_master(self, kind):
        key = ("plant", self.theme_name, kind)
        spr = self.sprites.get(key)
        if spr is None:
            wu, hu = self.PLANT_BOX[kind]
            R = self.PLANT_REF
            surf = pygame.Surface((int(wu * R) + 6, int(hu * R) + 6), pygame.SRCALPHA)
            ax, ay = surf.get_width() / 2, surf.get_height() - 3
            real = self.screen
            self.screen = surf
            try:
                self._plant_vector(kind, ax, ay, R, 1.0, 0.0)
            finally:
                self.screen = real
            spr = self.sprites[key] = (surf, ax, ay)
        return spr

    def draw_plant(self, cam, p, depth):
        x, z, var, scale, kind = p
        base = cam.to_cam(x, 0, z)
        if base[2] < NEAR:
            return
        bx, by = cam.project(base)
        if bx < -300 or bx > W + 300:
            return
        ppu = cam.focal / base[2]
        kind = self._plant_kind(var, kind)
        k = ppu * scale / self.PLANT_REF
        master, ax, ay = self._plant_master(kind)
        hpx = int(master.get_height() * k)
        if hpx < 2:
            return
        if hpx > 320:
            # very close: draw the vector version (sharp, and keeps the cache small)
            self._plant_vector(kind, bx, by, ppu, scale, depth)
            return
        th = self.th
        t = clamp((depth - th["fog_start"]) / (th["fog_end"] - th["fog_start"]), 0.0, 1.0)
        fog_step = int(t * t * (3 - 2 * t) * 8)
        key = (self.theme_name, kind, hpx >> 1, fog_step)
        img = self.plant_cache.get(key)
        if img is None:
            if len(self.plant_cache) > 900:
                self.plant_cache.clear()
            q = (hpx >> 1) * 2 / master.get_height()
            img = pygame.transform.smoothscale(master, (max(1, int(master.get_width() * q)), max(1, int(master.get_height() * q))))
            if fog_step:
                f = fog_step / 8
                kk = int(255 * (1 - f))
                img.fill((kk, kk, kk), special_flags=pygame.BLEND_RGB_MULT)
                hz = th["haze"]
                img.fill((int(hz[0] * f), int(hz[1] * f), int(hz[2] * f)), special_flags=pygame.BLEND_RGB_ADD)
            self.plant_cache[key] = img
        sc = img.get_height() / master.get_height()
        self.screen.blit(img, (bx - ax * sc, by - ay * sc))

    def _plant_vector(self, kind, bx, by, ppu, scale, depth):
        th = self.th
        s = self.screen
        fill = self.fog(th["tree_fill"], depth)
        line = self.fog(th["tree_line"], depth)
        u = scale * ppu                      # pixels per world unit for this one
        if kind == "palm":
            h = 10.0 * u
            lean = 1.5 * u
            left, right = [], []
            for k in range(7):
                t = k / 6
                x = bx + lean * t * t
                y = by - h * t
                w = (0.42 - 0.16 * t) * u
                left.append((x - w, y))
                right.append((x + w, y))
            trunk = blend(fill, line, 0.3)
            fillpoly(s, trunk, left + right[::-1])
            if u > 4:                                  # the rings up the trunk
                ring = blend(trunk, (0, 0, 0), 0.35)
                for k in range(1, 12):
                    t = k / 12
                    x = bx + lean * t * t
                    y = by - h * t
                    w = (0.42 - 0.16 * t) * u
                    pygame.draw.line(s, ring, (x - w, y), (x + w * 0.6, y - 0.12 * u), 1)
            tx, ty = bx + lean, by - h
            # fronds: broad leaves arching out and drooping at the tips
            for a, L, droop in ((-178, 4.8, 0.95), (-148, 4.6, 0.6), (-118, 3.9, 0.35), (-88, 3.0, 0.2),
                                (-60, 3.9, 0.35), (-30, 4.6, 0.6), (-2, 4.8, 0.95), (-200, 3.6, 1.15),
                                (20, 3.6, 1.15)):
                r = math.radians(a)
                ca_, sa_ = math.cos(r), math.sin(r)
                side_a, side_b = [], []
                rib = []
                for k in range(9):
                    t = k / 8
                    px_ = tx + ca_ * L * u * t
                    py_ = ty + sa_ * L * u * t * 0.75 + droop * L * u * t * t
                    # direction of the curve here, for the leaf's width
                    dxv = ca_ * L
                    dyv = sa_ * L * 0.75 + 2 * droop * L * t
                    ln = math.hypot(dxv, dyv) or 1.0
                    nx, ny = -dyv / ln, dxv / ln
                    wdt = 0.62 * u * math.sin(math.pi * min(1.0, t * 1.05)) ** 0.7
                    side_a.append((px_ + nx * wdt, py_ + ny * wdt))
                    side_b.append((px_ - nx * wdt * 0.55, py_ - ny * wdt * 0.55))
                    rib.append((px_, py_))
                fillpoly(s, fill, side_a + side_b[::-1])
                if u > 5:
                    pygame.draw.lines(s, line, False, rib, 1)
                if u > 9:                              # leaflet cuts along the edge
                    for k in range(2, 8):
                        pygame.draw.line(s, line, rib[k], side_a[k], 1)
            for ox in (-0.35, 0.3, 0.0):
                pygame.draw.circle(s, blend(fill, (0, 0, 0), 0.3), (tx + ox * u, ty + (0.5 if ox else 0.75) * u),
                                   max(1, 0.3 * u))
            return
        if kind == "cactus":
            w = max(1, int(0.55 * u))
            pygame.draw.line(s, fill, (bx, by), (bx, by - 5.6 * u), w * 2)
            pygame.draw.circle(s, fill, (bx, by - 5.6 * u), w)
            for sx, y0, y1 in ((-1.4, 2.4, 4.4), (1.3, 3.0, 4.9)):
                xa = bx + sx * u
                pygame.draw.line(s, fill, (bx, by - y0 * u), (xa, by - y0 * u), w + 1)
                pygame.draw.line(s, fill, (xa, by - y0 * u), (xa, by - y1 * u), int(w * 1.5))
                pygame.draw.circle(s, fill, (xa, by - y1 * u), int(w * 0.75))
            if u > 6:
                pygame.draw.line(s, line, (bx + w * 0.4, by), (bx + w * 0.4, by - 5.4 * u), 1)
            return
        if kind == "bush":
            r = 1.25 * u
            for ox, oy, rr in ((-0.85, 0.85, 0.85), (0.8, 0.8, 0.8), (0.0, 1.25, 1.0)):
                pygame.draw.circle(s, fill, (bx + ox * r, by - oy * r), rr * r)
            if u > 6:
                pygame.draw.circle(s, line, (bx, by - 1.25 * r), r, 1)
            return
        if kind == "umbrella":
            white = self.fog(self.white_ish, depth)
            dark = self.fog(blend(th["struct_fill"], (0, 0, 0), 0.4), depth)
            h = 2.8 * u
            pygame.draw.line(s, dark, (bx, by), (bx, by - h), max(1, int(0.12 * u)))
            apex = (bx, by - h - 0.6 * u)
            rim = [(bx + math.cos(math.radians(a)) * 2.0 * u, by - h + 0.25 * u - math.sin(math.radians(a)) * 0.25 * u)
                   for a in range(180, -1, -30)]
            for k in range(len(rim) - 1):
                fillpoly(s, white if k % 2 == 0 else dark, [apex, rim[k], rim[k + 1]])
            return
        if kind == "lifeguard":
            white = self.fog(self.white_ish, depth)
            dark = self.fog(blend(th["struct_fill"], (0, 0, 0), 0.45), depth)
            wpx = max(1, int(0.14 * u))
            for sx in (-1.3, 1.3):
                pygame.draw.line(s, dark, (bx + sx * u, by), (bx + sx * 0.8 * u, by - 3.2 * u), wpx)
            fillpoly(s, white, [(bx - 1.6 * u, by - 3.2 * u), (bx + 1.6 * u, by - 3.2 * u),
                                (bx + 1.6 * u, by - 5.2 * u), (bx - 1.6 * u, by - 5.2 * u)])
            fillpoly(s, dark, [(bx - 1.0 * u, by - 3.9 * u), (bx + 1.0 * u, by - 3.9 * u),
                               (bx + 1.0 * u, by - 4.8 * u), (bx - 1.0 * u, by - 4.8 * u)])
            fillpoly(s, dark, [(bx - 2.0 * u, by - 5.2 * u), (bx + 2.0 * u, by - 5.2 * u), (bx, by - 6.2 * u)])
            pygame.draw.line(s, dark, (bx + 0.4 * u, by), (bx + 0.4 * u, by - 3.2 * u), wpx)
            pygame.draw.line(s, dark, (bx, by - 6.0 * u), (bx, by - 7.2 * u), wpx)
            fillpoly(s, white, [(bx, by - 7.2 * u), (bx + 1.0 * u, by - 6.9 * u), (bx, by - 6.6 * u)])
            return
        if kind == "bale":
            hay = self.fog(blend(self.white_ish, th["ground"], 0.3), depth)
            r = pygame.Rect(0, 0, 2.4 * u, 1.6 * u)
            r.midbottom = (bx, by)
            pygame.draw.rect(s, hay, r, border_radius=int(0.5 * u))
            if u > 5:
                c = (r.centerx - 0.4 * u, r.centery)
                for rr in (0.62, 0.36):
                    pygame.draw.circle(s, line, c, rr * u, 1)
            return
        if kind == "silo":
            white = self.fog(self.white_ish, depth)
            dark = self.fog(blend(self.white_ish, (0, 0, 0), 0.35), depth)
            w, h = 2.4 * u, 14.5 * u
            pygame.draw.rect(s, white, (bx - w, by - h, w * 2, h))
            pygame.draw.rect(s, dark, (bx + w * 0.45, by - h, w * 0.55, h))
            pygame.draw.ellipse(s, white, (bx - w, by - h - w * 0.7, w * 2, w * 1.4))
            if u > 3:
                for k in range(1, 6):
                    y = by - h * k / 6
                    pygame.draw.line(s, dark, (bx - w, y), (bx + w, y), 1)
            return
        if kind.startswith("cliff"):
            fill_r, line_r = (self.fog(c, depth) for c in self.rock)
            rnd = random.Random(int(kind[-1]) * 31 + 7)
            top = []
            n = 9
            for k in range(n + 1):
                t = k / n
                hgt = (0.35 + 0.65 * math.sin(t * math.pi) ** 0.7) * rnd.uniform(6.5, 10.0)
                top.append((bx + (t - 0.5) * 15.0 * u, by - hgt * u))
            pts = [(bx - 7.5 * u, by)] + top + [(bx + 7.5 * u, by)]
            fillpoly(s, fill_r, pts)
            shade = blend(fill_r, (0, 0, 0), 0.3)
            fillpoly(s, shade, [top[n // 2], top[n // 2 + 1], top[-1], (bx + 7.5 * u, by), (bx + 1.0 * u, by)])
            if u > 2:
                pygame.draw.lines(s, line_r, False, top, 1)
                for k in (2, 4, 6):
                    x0, y0 = top[k]
                    pygame.draw.line(s, line_r, (x0, y0 + 0.6 * u), (x0 + rnd.uniform(-1, 1) * u, by - 1.0 * u), 1)
            return
        if kind == "rock":
            wr = 2.2 * scale * ppu
            hr = 1.6 * scale * ppu
            pts = [(bx - wr, by), (bx - wr * 0.8, by - hr * 0.6), (bx - wr * 0.3, by - hr),
                   (bx + wr * 0.4, by - hr * 0.85), (bx + wr, by - hr * 0.3), (bx + wr * 0.9, by)]
            fillpoly(s, fill, pts)
            pygame.draw.lines(s, line, False, pts[:-1], 1)
            return
        if kind == "dead":
            h = 7 * scale * ppu
            wpx = max(1, int(0.35 * scale * ppu))
            pygame.draw.line(s, line, (bx, by), (bx, by - h), wpx)
            for fy, dxs in ((0.55, -0.35), (0.7, 0.3), (0.85, -0.2)):
                y0 = by - h * fy
                pygame.draw.line(s, line, (bx, y0), (bx + dxs * h, y0 - h * 0.22), max(1, wpx // 2))
            return
        if kind in ("pine", "pine_snow"):
            h = 9 * scale * ppu
            wr = 2.6 * scale * ppu
            pygame.draw.line(s, line, (bx, by), (bx, by - h * 0.12), max(1, int(0.4 * scale * ppu)))
            for y0f, y1f, wf in ((0.10, 0.55, 1.0), (0.35, 0.80, 0.75), (0.60, 1.0, 0.5)):
                y0, y1 = by - h * y0f, by - h * y1f
                tri = [(bx - wr * wf, y0), (bx + wr * wf, y0), (bx, y1)]
                fillpoly(s, fill, tri)
                if kind == "pine_snow":
                    cap = [(bx - wr * wf * 0.45, y1 + (y0 - y1) * 0.45),
                           (bx + wr * wf * 0.45, y1 + (y0 - y1) * 0.45), (bx, y1)]
                    fillpoly(s, self.fog((250, 250, 250), depth), cap)
                elif ppu * scale > 6:
                    pygame.draw.aalines(s, line, True, tri)
            return
        h = 7.5 * scale * ppu
        rr = 2.6 * scale * ppu
        pygame.draw.line(s, line, (bx, by), (bx, by - h * 0.5), max(1, int(0.45 * scale * ppu)))
        cy = by - h * 0.62
        pygame.draw.circle(s, fill, (bx, cy), rr)
        pygame.draw.circle(s, fill, (bx - rr * 0.6, cy + rr * 0.3), rr * 0.7)
        pygame.draw.circle(s, fill, (bx + rr * 0.6, cy + rr * 0.25), rr * 0.75)
        if ppu * scale > 5:
            pygame.draw.circle(s, line, (bx, cy), rr, 1)

    def draw_lamp(self, cam, lp, depth):
        x, z, i, side = lp
        street = self.scenery.lamp_style == "street"
        top = 8.6 if street else 9.0
        a, b = cam.to_cam(x, 0, z), cam.to_cam(x, top, z)
        if a[2] < NEAR or b[2] < NEAR:
            return
        s = self.screen
        pa, pb = cam.project(a), cam.project(b)
        ppu = cam.focal / a[2]
        night = self.th["lamps"]
        if depth < self.draw_dist:
            pole = (70, 70, 70) if night else blend(self.th["struct_line"], self.th["struct_fill"], 0.5)
            pygame.draw.line(s, self.fog(pole, depth), pa, pb, max(1, int(0.25 * ppu)))
            if street:                         # the arm reaches out over the road
                rx, rz = self.track.right[i % self.track.n]
                heads = []
                for sd in ((side,) if side else (1, -1)):
                    e = cam.to_cam(x - rx * sd * 3.2, top + 0.4, z - rz * sd * 3.2)
                    if e[2] > NEAR:
                        pe = cam.project(e)
                        pygame.draw.line(s, self.fog(pole, depth), pb, pe, max(1, int(0.2 * ppu)))
                        heads.append(pe)
                if len(heads) == 2 and night:
                    r = clamp(0.55 * ppu, 1.5, 9)
                    for hp in heads[1:]:
                        self.glow(hp, min(r * 6, 60), 120)
                        pygame.draw.circle(s, WHITE, hp, r)
                if heads:
                    pb = heads[0]
        if not night:
            if street and depth < 150:
                r = clamp(0.4 * ppu, 1, 6)
                pygame.draw.rect(s, self.fog((190, 190, 190), depth), (pb[0] - r * 1.5, pb[1], r * 3, r))
            return
        # light head is never fogged: a string of lights in the dark
        r = clamp(0.55 * ppu, 1.5, 9)
        self.glow(pb, min(r * 6, 60), 120)
        pygame.draw.circle(s, WHITE, pb, r)

    def _box(self, cam, cx, cz, ux, uz, hu, hv, y0, y1, fill, line, face_cb=None):
        """Axis-aligned-to-(u,v) box. face_cb(face_name, cam_pts) may decorate a face."""
        vx, vz = uz, -ux
        corners = {}
        for su in (-1, 1):
            for sv in (-1, 1):
                for y in (y0, y1):
                    corners[(su, sv, y)] = (cx + ux * hu * su + vx * hv * sv, y, cz + uz * hu * su + vz * hv * sv)
        faces = (
            ("u+", ((1, -1, y0), (1, 1, y0), (1, 1, y1), (1, -1, y1)), (ux, 0, uz)),
            ("u-", ((-1, 1, y0), (-1, -1, y0), (-1, -1, y1), (-1, 1, y1)), (-ux, 0, -uz)),
            ("v+", ((-1, 1, y0), (1, 1, y0), (1, 1, y1), (-1, 1, y1)), (vx, 0, vz)),
            ("v-", ((1, -1, y0), (-1, -1, y0), (-1, -1, y1), (1, -1, y1)), (-vx, 0, -vz)),
            ("top", ((-1, -1, y1), (-1, 1, y1), (1, 1, y1), (1, -1, y1)), (0, 1, 0)),
            ("bot", ((-1, -1, y0), (1, -1, y0), (1, 1, y0), (-1, 1, y0)), (0, -1, 0)),
        )
        for name, ks, nrm in faces:
            w = [corners[k] for k in ks]
            mx = sum(p[0] for p in w) / 4
            my = sum(p[1] for p in w) / 4
            mz = sum(p[2] for p in w) / 4
            if nrm[0] * (cam.x - mx) + nrm[1] * (cam.y - my) + nrm[2] * (cam.z - mz) <= 0:
                continue
            cpts = [cam.to_cam(*p) for p in w]
            cq = clip_poly(cpts)
            if len(cq) < 3:
                continue
            d = max(p[2] for p in cq)
            lum = 0.6 + 0.4 * max(0.0, nrm[0] * LIGHT[0] + nrm[1] * LIGHT[1] + nrm[2] * LIGHT[2])
            sp = [cam.project(p) for p in cq]
            fillpoly(self.screen, self.fog(tuple(int(c * lum) for c in fill), d), sp)
            if face_cb is None or not face_cb(name, cpts, d):
                pygame.draw.polygon(self.screen, self.fog(line, d), sp, 1)

    def draw_gantry(self, cam):
        t = self.track
        i = self.scenery.gantry
        (cx, cz), (rx, rz), (tx, tz) = t.center[i], t.right[i], t.tangent[i]
        th = self.th
        span = t.width / 2 + 1.6
        fill, line = th["struct_fill"], th["struct_line"]
        for sgn in (-1, 1):
            px, pz = cx + rx * span * sgn, cz + rz * span * sgn
            self._box(cam, px, pz, tx, tz, 0.45, 0.45, 0, 6.3, fill, line)

        def beam_face(name, cpts, d):
            if name not in ("u+", "u-"):
                return False
            # checker pattern across the beam face
            a, b, c, e = cpts      # bottom-left, bottom-right, top-right, top-left (in face order)
            cols, rows = 14, 2
            for ci in range(cols):
                for ri in range(rows):
                    def lerp3(p, q, u):
                        return (p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u, p[2] + (q[2] - p[2]) * u)
                    u0, u1 = ci / cols, (ci + 1) / cols
                    v0, v1 = ri / rows, (ri + 1) / rows
                    bl, br = lerp3(a, b, u0), lerp3(a, b, u1)
                    tl, tr = lerp3(e, c, u0), lerp3(e, c, u1)
                    q = (lerp3(bl, tl, v0), lerp3(br, tr, v0), lerp3(br, tr, v1), lerp3(bl, tl, v1))
                    cq = clip_poly(q)
                    if len(cq) >= 3 and (ci + ri) % 2 == 0:
                        fillpoly(self.screen, self.fog((240, 240, 240), d),
                                            [cam.project(p) for p in cq])
            # start lights on the approach side
            ls = self.lights_state
            if name == "u-" and ls is not None:
                reds, green = ls
                for k in range(3):
                    u = 0.62 - 0.12 * k       # this face is seen mirrored from the grid
                    p = lerp3(lerp3(a, b, u), lerp3(e, c, u), 0.5)
                    if p[2] < NEAR:
                        continue
                    col = (GREEN if k == 2 else None) if green else (RED if k < min(reds, 2) else None)
                    rr = clamp(0.3 * cam.focal / p[2], 2, 18 * cam.focal / FOCAL)
                    pp = cam.project(p)
                    pygame.draw.circle(self.screen, (0, 0, 0), pp, rr * 1.4)
                    if col:
                        if rr > 5:                  # close up: a soft halo round the lamp
                            halo = self._lamp_halo(col, int(rr))
                            self.screen.blit(halo, (pp[0] - halo.get_width() / 2, pp[1] - halo.get_height() / 2),
                                             special_flags=pygame.BLEND_ADD)
                        pygame.draw.circle(self.screen, col, pp, rr)
                        pygame.draw.circle(self.screen, blend(col, (255, 255, 255), 0.55), pp, rr * 0.45)
            return False

        self._box(cam, cx, cz, tx, tz, 0.45, span + 0.4, 6.3, 7.7, (20, 20, 20), line, beam_face)

    def _lamp_halo(self, col, r):
        """A coloured glow for a start lamp (radius buckets, cached)."""
        r = max(6, r - r % 3)
        key = ("halo", col, r)
        surf = self.glows.get(key)
        if surf is None:
            size = r * 6
            yy, xx = np.mgrid[0:size, 0:size]
            d = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5) / (size / 2)
            a = np.clip(1 - d, 0, 1) ** 2.2 * 0.55
            surf = pygame.Surface((size, size))
            px = pygame.surfarray.pixels3d(surf)
            for c in range(3):
                px[:, :, c] = (a * col[c]).astype(np.uint8)
            del px
            self.glows[key] = surf
        return surf

    def draw_stand(self, cam, k, depth):
        th = self.th
        s = self.screen
        f0, b0, f1, b1, arr, opts = self.stand_segs[k]
        tc = cam.to_cam
        top = opts["top"]
        line_c = self.fog(th["struct_line"], depth)

        def poly(pts3, col):
            cq = clip_poly([tc(*p) for p in pts3])
            if len(cq) >= 3:
                fillpoly(s, self.fog(col, depth), [cam.project(p) for p in cq])

        def edge(p, q, w=1):
            ln = clip_line(tc(*p), tc(*q))
            if ln:
                pygame.draw.line(s, line_c, cam.project(ln[0]), cam.project(ln[1]), w)

        fill = th["struct_fill"]
        back = [(b0[0], 0, b0[1]), (b1[0], 0, b1[1]), (b1[0], top, b1[1]), (b0[0], top, b0[1])]
        slope = [(f0[0], 1.5, f0[1]), (f1[0], 1.5, f1[1]), (b1[0], top, b1[1]), (b0[0], top, b0[1])]
        front_side = (cam.x - b0[0]) * (f0[0] - b0[0]) + (cam.z - b0[1]) * (f0[1] - b0[1]) > 0
        if front_side:
            poly(back, blend(fill, (0, 0, 0), 0.25))
        poly([(f0[0], 0, f0[1]), (f1[0], 0, f1[1]), (f1[0], 1.5, f1[1]), (f0[0], 1.5, f0[1])], fill)
        poly(slope, blend(fill, (255, 255, 255), 0.12))
        if not front_side:
            poly(back, blend(fill, (0, 0, 0), 0.15))
        edge((f0[0], 1.5, f0[1]), (f1[0], 1.5, f1[1]))
        edge((b0[0], top, b0[1]), (b1[0], top, b1[1]))
        if depth < 90 and front_side:
            for v in (0.25, 0.5, 0.75):                    # seat rows
                edge((f0[0] + (b0[0] - f0[0]) * v, 1.5 + (top - 1.5) * v, f0[1] + (b0[1] - f0[1]) * v),
                     (f1[0] + (b1[0] - f1[0]) * v, 1.5 + (top - 1.5) * v, f1[1] + (b1[1] - f1[1]) * v))
        if opts["roof"]:
            m0 = (f0[0] + (b0[0] - f0[0]) * 0.3, f0[1] + (b0[1] - f0[1]) * 0.3)
            m1 = (f1[0] + (b1[0] - f1[0]) * 0.3, f1[1] + (b1[1] - f1[1]) * 0.3)
            rt = top + 3
            poly([(m0[0], rt, m0[1]), (m1[0], rt, m1[1]), (b1[0], rt, b1[1]), (b0[0], rt, b0[1])],
                 blend(fill, (0, 0, 0), 0.4))
            edge((m0[0], rt, m0[1]), (m1[0], rt, m1[1]))
            edge((b0[0], top, b0[1]), (b0[0], rt, b0[1]), 2)
        # crowd: one numpy projection per stand segment, then tiny squares
        if depth < 120 and self.q["crowd"]:
            if len(arr):
                dx = arr[:, 0] - cam.x
                dy = arr[:, 1] - cam.y
                dz = arr[:, 2] - cam.z
                f = dx * cam.ca + dz * cam.sa
                d = f * cam.cp - dy * cam.sp
                ok = d > NEAR
                if ok.any():
                    focal = cam.focal
                    xs = (W / 2 + (dx * cam.sa - dz * cam.ca)[ok] / d[ok] * focal).tolist()
                    ys = (H / 2 - (f * cam.sp + dy * cam.cp)[ok] / d[ok] * focal).tolist()
                    shades = arr[ok, 3].tolist()
                    r = int(clamp(0.16 * focal / max(depth, 1), 1, 3))
                    fog = self.fog
                    rect = pygame.draw.rect
                    for x, y, v in zip(xs, ys, shades):
                        v = int(60 + 190 * v)
                        rect(s, fog((v, v, v), depth), (x - r, y - r, r * 2, r * 2))

    def draw_particle(self, cam, cc, p):
        s = self.screen
        if p[10]:                         # spark: short bright streak
            tail = cam.to_cam(p[0] - p[3] * 0.025, p[1] - p[4] * 0.025, p[2] - p[5] * 0.025)
            if tail[2] < NEAR:
                return
            pygame.draw.line(s, WHITE, cam.project(cc), cam.project(tail), 2)
            return
        rad = p[8] * cam.focal / cc[2]
        if rad >= 1:
            # soft puff: a round alpha falloff that thins out over its life
            fade = p[6] / p[7]
            col = self.fog(p[9], cc[2])
            alpha = p[11] * (1 - fade) ** 1.3 * (1 - 0.5 * min(1.0, cc[2] / 120))
            if alpha < 0.03:
                return
            r = int(min(rad * 1.25, 52))
            img = self._puff(r, col[0], alpha)
            x, y = cam.project(cc)
            s.blit(img, (x - img.get_width() // 2, y - img.get_height() // 2))

    def _puff(self, rad, grey, alpha):
        rb = rad if rad < 12 else rad - rad % 3
        g = min(255, int(grey) // 12 * 12 + 6)
        ab = max(8, min(255, int(alpha * 255) // 12 * 12))
        key = (rb, g, ab)
        img = self.puffs.get(key)
        if img is None:
            if len(self.puffs) > 1500:
                self.puffs.clear()
            mask = self.puff_masks.get(rb)
            if mask is None:
                size = rb * 2 + 2
                yy, xx = np.mgrid[0:size, 0:size]
                d = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5) / max(rb, 1)
                a = (np.clip(1 - d * d, 0, 1) ** 1.6 * 255).astype(np.uint8)
                mask = pygame.Surface((size, size), pygame.SRCALPHA)
                mask.fill((255, 255, 255, 255))
                pygame.surfarray.pixels_alpha(mask)[:] = a.T
                self.puff_masks[rb] = mask
            img = mask.copy()
            img.fill((g, g, g, ab), special_flags=pygame.BLEND_RGBA_MULT)
            self.puffs[key] = img
        return img

    # headlight beam: one merged cone per car, many thin layers drawn dim/long first then
    # bright/short on top, so the stacked layers already form a smooth falloff
    BEAM_SHAPE = ((0.55, 0.78), (0.9, 1.0), (1.0, 0.62), (1.05, 0.0))

    @staticmethod
    def _beam_layers(count, length=56.0, peak=112):
        out = []
        for k in range(count):
            u = k / max(1, count - 1)                       # 0 = outer/long, 1 = inner/short
            out.append((length * (1 - 0.86 * u), 0.26 - 0.15 * u, int(8 + (peak - 8) * u ** 1.15)))
        return out

    def _beam_shape(self, count):
        """Local (forward, sideways) outline of every layer: arrays shaped (layers, points)."""
        key = ("beam", count)
        cached = self.fog_cache.get(key)
        if cached is not None:
            return cached
        ds, os_, vals = [], [], []
        for length, spread, val in self._beam_layers(count):
            w = 0.95 + length * spread
            edge = [(0.4, 0.95)] + [(length * u, w * wf) for u, wf in self.BEAM_SHAPE]
            pts = edge + [(d, -o) for d, o in reversed(edge[:-1])]
            ds.append([2.3 + d for d, _ in pts])
            os_.append([o for _, o in pts])
            vals.append(val)
        cached = self.fog_cache[key] = (np.array(ds), np.array(os_), vals)
        return cached

    def draw_headlights(self, cam, cars):
        """Night: real light. Each car throws a layered cone into a light buffer which is
        added onto the scene, brightening the road and markings underneath."""
        self._light_buffer()
        ls = self.light_surf
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        focal = cam.focal
        hW, hH = W / 2, H / 2
        x0, y0, x1, y1 = W, H, 0, 0
        drew = False
        for car in cars:
            d = cam.to_cam(car.x, 0, car.z)[2]
            if not (-60 < d < (150 if car.is_player else 100)):
                continue
            Dl, Ol, vals = self._beam_shape(12 if car.is_player else 6)
            fx, fz = math.cos(car.a), math.sin(car.a)
            rx, rz = fz, -fx
            wx = (car.x - cam.x) + fx * Dl + rx * Ol
            wz = (car.z - cam.z) + fz * Dl + rz * Ol
            dy = 0.02 - cam.y
            f = wx * ca + wz * sa
            X = wx * sa - wz * ca
            Y = f * sp + dy * cp
            D = f * cp - dy * sp
            behind = (D < NEAR).any(axis=1).tolist()
            Ds = np.maximum(D, NEAR)
            SX = (hW + X / Ds * focal).tolist()
            SY = (hH - Y / Ds * focal).tolist()
            for li, val in enumerate(vals):
                if behind[li]:
                    poly = clip_poly(list(zip(X[li].tolist(), Y[li].tolist(), D[li].tolist())))
                    if len(poly) < 3:
                        continue
                    xs = [hW + x / z * focal for x, y, z in poly]
                    ys = [hH - y / z * focal for x, y, z in poly]
                else:
                    xs, ys = SX[li], SY[li]
                fillpoly(ls, (val, val, val), list(zip(xs, ys)))
                if li == 0 or behind[li]:              # the outer layer bounds the rest
                    x0, x1 = min(x0, min(xs)), max(x1, max(xs))
                    y0, y1 = min(y0, min(ys)), max(y1, max(ys))
                drew = True
        if not drew:
            return
        rect = pygame.Rect(int(x0) - 8, int(y0) - 8, int(x1 - x0) + 16, int(y1 - y0) + 16).clip(ls.get_rect())
        if rect.w < 4 or rect.h < 4:
            return
        if self.q.get("beam_blur"):
            sub = ls.subsurface(rect)
            small = pygame.transform.smoothscale(sub, (max(1, rect.w // 9), max(1, rect.h // 9)))
            self.screen.blit(pygame.transform.smoothscale(small, rect.size), rect.topleft,
                             special_flags=pygame.BLEND_ADD)
        else:
            self.screen.blit(ls, rect.topleft, rect, special_flags=pygame.BLEND_ADD)
        ls.fill((0, 0, 0), rect)

    def start_line(self, cam, i):
        t = self.track
        j = i + 1
        cols = 10
        out = []
        L0, R0, L1, R1 = t.left_edge[i], t.right_edge[i], t.left_edge[j], t.right_edge[j]

        def lerp(a, b, u):
            return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
        for k in range(cols):
            u0, u1 = k / cols, (k + 1) / cols
            quad = (lerp(L0, R0, u0), lerp(L0, R0, u1), lerp(L1, R1, u1), lerp(L1, R1, u0))
            col = (238, 238, 238) if (k + i) % 2 == 0 else (12, 12, 12)
            out.append((col, tuple(cam.to_cam(p[0], 0.01, p[1]) for p in quad)))
        return out

    # ----------------------------------------------------------- cars
    # ----------------------------------------------------------- car sprites (far LOD)
    SPRITE_REF = 20.0          # sprites are rendered with the car this far from the camera
    SPRITE_YAWS = 64           # 5.6 degree steps
    SPRITE_ELEVS = (2.0, 5.0, 9.0, 14.0)
    SPRITE_BUDGET = 2          # new sprites rendered per frame (the rest draw as meshes)

    def _car_sprite(self, yaw_i, elev_i, braking, body, livery="PLAIN", paint=None):
        """Render (once) how a bot looks from a given angle; cached per theme, body, livery."""
        key = (self.theme_name, body, livery, yaw_i, elev_i, braking)
        spr = self.sprites.get(key)
        if spr is not None:
            return spr
        if self.sprite_budget <= 0:
            return None
        self.sprite_budget -= 1
        saved = (W, H)
        _set_dims(FULL_W, FULL_H)
        try:
            return self._render_car_sprite(key, yaw_i, elev_i, braking, body, livery, paint)
        finally:
            _set_dims(*saved)

    def _render_car_sprite(self, key, yaw_i, elev_i, braking, body, livery, paint=None):
        if not hasattr(self, "sprite_canvas"):
            self.sprite_canvas = pygame.Surface((FULL_W, FULL_H), pygame.SRCALPHA)
        canvas = self.sprite_canvas
        # at SPRITE_REF a car (or a truck) fits well inside the middle of the canvas
        region = pygame.Rect(W // 2 - 380, H // 2 - 200, 760, 400)
        canvas.fill((0, 0, 0, 0), region)
        elev = math.radians(self.SPRITE_ELEVS[elev_i])
        vcam = Camera()
        vcam.focal = FOCAL
        vcam.set_pitch(elev)
        vcam.yaw = 0.0
        vcam.ca, vcam.sa = 1.0, 0.0
        vcam.x, vcam.y, vcam.z = -self.SPRITE_REF * math.cos(elev), self.SPRITE_REF * math.sin(elev), 0.0

        class Pose:            # a stand-in car at the origin
            pass
        pose = Pose()
        pose.x = pose.z = 0.0
        pose.a = yaw_i * 2 * math.pi / self.SPRITE_YAWS
        pose.roll = pose.pitch = 0.0
        pose.is_player, pose.braking, pose.off_track = False, braking, False
        pose.build = {"body": body, "livery": livery}
        pose.paint = paint
        real = self.screen
        self.screen = canvas
        try:
            self.draw_car(vcam, pose, mesh=True)
        finally:
            self.screen = real
        box = canvas.subsurface(region).get_bounding_rect().move(region.topleft)
        img = canvas.subsurface(box).copy()
        spr = self.sprites[key] = (img, W / 2 - box.x, H / 2 - box.y, {})
        return spr

    def draw_showcase(self, build, yaw, center, dist=9.6, elev=17.0):
        """The garage turntable: your car (white) with its ground centre at `center`."""
        saved = (W, H)
        _set_dims(FULL_W, FULL_H)
        try:
            self._draw_showcase(build, yaw, center, dist, elev)
        finally:
            _set_dims(*saved)

    def _draw_showcase(self, build, yaw, center, dist, elev):
        if not hasattr(self, "show_canvas"):
            self.show_canvas = pygame.Surface((FULL_W, FULL_H), pygame.SRCALPHA)
        canvas = self.show_canvas
        region = pygame.Rect(W // 2 - 380, H // 2 - 220, 760, 400)
        canvas.fill((0, 0, 0, 0), region)
        e = math.radians(elev)
        vcam = Camera()
        vcam.focal = FOCAL
        vcam.set_pitch(e)
        vcam.ca, vcam.sa = 1.0, 0.0
        vcam.x, vcam.y, vcam.z = -dist * math.cos(e), dist * math.sin(e), 0.0

        class Pose:
            pass
        pose = Pose()
        pose.x = pose.z = 0.0
        pose.a = yaw
        pose.roll = pose.pitch = 0.0
        pose.is_player, pose.braking, pose.off_track = True, False, False
        pose.build = build
        real = self.screen
        self.screen = canvas
        try:
            self.draw_car(vcam, pose, mesh=True)
        finally:
            self.screen = real
        self.screen.blit(canvas, (center[0] - W // 2 + region.x, center[1] - H // 2 + region.y), region)

    def _draw_car_sprite(self, cam, car, depth):
        dx, dz = car.x - cam.x, car.z - cam.z
        view = math.atan2(dz, dx)
        yaw_i = int(round(((car.a - view) % (2 * math.pi)) / (2 * math.pi) * self.SPRITE_YAWS)) % self.SPRITE_YAWS
        elev = math.degrees(math.atan2(cam.y - 0.6, math.hypot(dx, dz)))
        elev_i = min(range(len(self.SPRITE_ELEVS)), key=lambda i: abs(self.SPRITE_ELEVS[i] - elev))
        spr = self._car_sprite(yaw_i, elev_i, bool(car.braking), car.build["body"],
                               car.build.get("livery", "PLAIN"), getattr(car, "paint", None))
        if spr is None:                    # sprite budget spent this frame: draw the mesh
            self.draw_car(cam, car, mesh=True)
            return
        img, ax, ay, tints = spr
        # fog: blend the sprite toward the haze (cached per fog step)
        th = self.th
        t = clamp((depth - th["fog_start"]) / (th["fog_end"] - th["fog_start"]), 0.0, 1.0)
        t = t * t * (3 - 2 * t)
        step = int(t * 8)
        if step:
            tinted = tints.get(step)
            if tinted is None:
                f = step / 8
                tinted = img.copy()
                k = int(255 * (1 - f))
                tinted.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
                hz = th["haze"]
                tinted.fill((int(hz[0] * f), int(hz[1] * f), int(hz[2] * f)), special_flags=pygame.BLEND_RGB_ADD)
                tints[step] = tinted
            img = tinted
        sc = self.SPRITE_REF / depth * cam.focal / FOCAL
        w, h = max(1, int(img.get_width() * sc)), max(1, int(img.get_height() * sc))
        bx, by = cam.project(cam.to_cam(car.x, 0, car.z))
        self.screen.blit(pygame.transform.smoothscale(img, (w, h)), (bx - ax * sc, by - ay * sc))

    def draw_car(self, cam, car, ghost=None, mesh=False):
        s = self.screen
        th = self.th
        if (not mesh and ghost is None and not car.is_player):
            d = cam.to_cam(car.x, 0, car.z)[2]
            if d > max(self.SPRITE_REF, self.q["car_near"] * 0.3):
                self._draw_car_sprite(cam, car, d)
                return
        if ghost is not None:
            x, z, a = ghost
            roll = pitch = 0.0
            is_player, braking, off_track = False, False, False
            M = CAR_MESHES[self.ghost_body]
        else:
            x, z, a = car.x, car.z, car.a
            roll, pitch = car.roll, car.pitch
            is_player, braking, off_track = car.is_player, car.braking, car.off_track
            M = CAR_MESHES[car.build["body"]]
        fx, fz = math.cos(a), math.sin(a)
        rx, rz = fz, -fx
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        focal = cam.focal
        hW, hH = W / 2, H / 2

        # every vertex of the car in camera space, in one numpy pass
        LF, LR = M.LF, M.LR
        wx = (x - cam.x) + fx * LF + rx * LR
        wz = (z - cam.z) + fz * LF + rz * LR
        dy = (M.Y - roll * LR - pitch * LF) - cam.y
        f = wx * ca + wz * sa
        Xc = wx * sa - wz * ca
        Uc = f * sp + dy * cp
        Dc = f * cp - dy * sp
        Ds = np.maximum(Dc, NEAR)
        V3 = list(zip(Xc.tolist(), Uc.tolist(), Dc.tolist()))
        S2 = list(zip((hW + Xc / Ds * focal).tolist(), (hH - Uc / Ds * focal).tolist()))
        behind = (Dc < NEAR).tolist()
        # back-face test + lambert shade for every face at once
        nwx = fx * M.NLF + rx * M.NLR
        nwz = fz * M.NLF + rz * M.NLR
        nwy = M.NY
        nf = nwx * ca + nwz * sa
        ci = M.CENTER
        vis = (-((nwx * sa - nwz * ca) * Xc[ci] + (nf * sp + nwy * cp) * Uc[ci]
                 + (nf * cp - nwy * sp) * Dc[ci]) > 0).tolist()
        lum = (0.55 + 0.45 * np.maximum(0.0, nwx * LIGHT[0] + nwy * LIGHT[1] + nwz * LIGHT[2])).tolist()
        fdep = Dc[ci].tolist()

        depth = V3[M.ORIGIN][2]
        night = th["night"]
        car_near = self.q["car_near"]
        near = depth < car_near    # level of detail: small/far cars skip the fine parts
        fog = self.fog
        aal = depth < car_near
        outline_ok = depth < car_near * 2.4
        decals = None
        paint = getattr(car, "paint", None) if car is not None else None
        if ghost is None:
            if paint is not None:
                base, edge, glass, decal = paint
            elif is_player:
                base, edge, glass, decal = (238, 238, 238), (0, 0, 0), (34, 34, 34), (22, 22, 22)
            else:
                base, edge, glass, decal = (52, 52, 52), (215, 215, 215), (14, 14, 14), (196, 196, 196)
            decals = M.DECALS.get(car.build.get("livery", "PLAIN"))
        else:
            base, edge, glass = None, (165, 165, 165), None
        edge_c = fog(edge, depth)

        def poly(idx, col, outline=True):
            if any(behind[i] for i in idx):
                pts = clip_poly([V3[i] for i in idx])
                if len(pts) < 3:
                    return None
                sp2 = [(hW + px / d * focal, hH - py / d * focal) for px, py, d in pts]
            else:
                sp2 = [S2[i] for i in idx]
            if col is not None:
                fillpoly(s, fog(col, depth), sp2)
            if outline and outline_ok:
                if aal:
                    pygame.draw.aalines(s, edge_c, True, sp2)
                else:
                    pygame.draw.lines(s, edge_c, True, sp2, 1)
            return sp2

        def shaded(col, fi):
            k = lum[fi]
            return (int(col[0] * k), int(col[1] * k), int(col[2] * k))

        if ghost is None:
            # contact shadow hugging the body footprint, darkening whatever is under the car
            under = th["ground"] if off_track else th["road"]
            poly(M.SHADOW, blend(under, (0, 0, 0), 0.6), outline=False)
            # tyre treads peeking under the body (drawn first, the body covers the rest)
            if near:
                for fi, idx in M.TREADS:
                    if vis[fi]:
                        poly(idx, (10, 10, 10), outline=False)

        faces = [(fdep[fi], fi, kind, idx, extra) for fi, kind, idx, extra in M.BODY if vis[fi]]
        if ghost is None:
            faces += [(fdep[fi], fi, kind, idx, extra) for fi, kind, idx, extra in M.WING if vis[fi]]
        faces.sort(key=lambda e: -e[0])

        for _, fi, kind, idx, extra in faces:
            if kind == "wing":
                if near:
                    for i0, i1 in M.STRUTS:
                        ln = clip_line(V3[i0], V3[i1])
                        if ln:
                            pygame.draw.line(s, edge_c, cam.project(ln[0]), cam.project(ln[1]), 2)
                poly(idx, shaded(base, fi))
                continue
            if base is None:
                poly(idx, None)
                continue
            poly(idx, shaded(glass if kind == "glass" else base, fi))
            if decals and depth < 34:               # liveries only up close
                for ck, d_idx in decals.get(("side", extra) if kind == "side" else extra, ()):
                    poly(d_idx, shaded(decal if ck == "d" else base, fi), outline=False)
            if kind == "side":
                side = extra
                if depth > car_near * 1.8:
                    continue
                if M.WINDOWS[side]:
                    poly(M.WINDOWS[side], shaded(glass, fi))
                if near:
                    for ring, hub in M.WHEELS[side]:
                        sp2 = poly(ring, (12, 12, 12), outline=False)
                        if sp2 and depth < 30:
                            poly(hub, (150, 150, 150) if is_player else (95, 95, 95), outline=False)
            elif kind == "tail":
                lit = braking
                for lamp in M.TAIL_LAMPS:
                    if night or lit:
                        if not any(behind[i] for i in lamp):
                            sp2 = [S2[i] for i in lamp]
                            mx = sum(p[0] for p in sp2) / 4
                            my = sum(p[1] for p in sp2) / 4
                            halo = [(mx + (px - mx) * 2.0, my + (py - my) * 2.6) for px, py in sp2]
                            fillpoly(s, (120, 120, 120) if lit else (70, 70, 70), halo)
                    poly(lamp, WHITE if (lit or night) else (170, 170, 170), outline=False)
            elif kind == "nose" and (near or night):
                for lamp in M.HEAD_LAMPS:
                    sp2 = poly(lamp, WHITE if night else (215, 215, 215), outline=False)
                    if sp2 and night and not is_player and depth < 170:      # oncoming glare
                        mx = sum(p[0] for p in sp2) / len(sp2)
                        my = sum(p[1] for p in sp2) / len(sp2)
                        self.glow((mx, my), clamp(2.6 * focal / depth, 4, 46), 150)



    # ----------------------------------------------------------- the setting (envs.py)
    def _env_arrays(self):
        """World-space geometry for the setting, derived once per scenery and kept on it."""
        sc = self.scenery
        cache = getattr(sc, "_render_cache", None)
        if cache is None:
            cache = sc._render_cache = self._build_env_cache(sc)
        for k, v in cache.items():
            setattr(self, k, v)

    def _build_env_cache(self, sc):
        out = {}
        faces, mids = [], []
        verts, fnorm, fpt = [], [], []
        wpts, whash, box_win = [], [], []
        for b in sc.boxes:
            if b.faces is None:
                b.faces = self._box_geometry(b)
            vmap = {}
            flist, wins = [], []
            for name, pts, n, win in b.faces:
                idx = []
                for p in pts:
                    key = (round(p[0], 3), round(p[1], 3), round(p[2], 3))
                    j = vmap.get(key)
                    if j is None:
                        j = vmap[key] = len(verts)
                        verts.append(p)
                    idx.append(j)
                fid = len(fnorm)
                fnorm.append(n)
                fpt.append(pts[0])
                if win is not None:
                    cells, h, ys = win
                    w0 = len(whash)
                    wpts.append(cells)
                    whash.extend(h.tolist())
                    wins.append((fid, w0, len(whash)))
                flist.append((name, idx, n, win, fid, pts))
            faces.append(flist)
            box_win.append(wins)
            mids.append((b.cx, b.cz, math.hypot(b.hu, b.hv)))
        out["box_faces"] = faces
        out["box_mid"] = np.array(mids, dtype=float).reshape(-1, 3)
        # signs hang in front of their gantry beam: always draw them after it
        out["box_bias"] = [-3.0 if b.style == "sign" else 0.0 for b in sc.boxes]
        out["bx_verts"] = np.array(verts, dtype=float).reshape(-1, 3)
        out["bx_fn"] = np.array(fnorm, dtype=float).reshape(-1, 3)
        out["bx_fp"] = np.array(fpt, dtype=float).reshape(-1, 3)
        out["bx_win"] = box_win
        out["win_pts"] = np.concatenate(wpts) if wpts else np.zeros((0, 3))
        out["win_hash"] = np.array(whash, dtype=float)
        if sc.walls:
            out["wall_mid"] = np.array([((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b, *_ in sc.walls])
            out["wall_pts"] = np.array([(a[0], a[1], b[0], b[1], w[2]) for w in sc.walls for a, b in [w[:2]]],
                                       dtype=float)
            lum = []
            for a, b, *_ in sc.walls:
                ln = max(1e-6, math.dist(a, b))
                nx, nz = (b[1] - a[1]) / ln, -(b[0] - a[0]) / ln
                lum.append(0.62 + 0.38 * abs(nx * LIGHT[0] + nz * LIGHT[2]))
            out["wall_lum"] = lum
            out["wall_bias"] = [w[5] if len(w) > 5 else 3.0 for w in sc.walls]
        else:
            out["wall_mid"] = np.zeros((0, 2))
            out["wall_pts"] = np.zeros((0, 5))
            out["wall_lum"] = []
            out["wall_bias"] = []
        props = [p for p in sc.props if p[0] not in ("fence", "runway_light")]
        out["prop_list"] = props
        out["prop_xz"] = np.array([(p[1], p[2]) for p in props], dtype=float).reshape(-1, 2)
        rails, posts = [], []
        for p in sc.props:
            if p[0] != "fence":
                continue
            pts = p[3][0]
            for k in range(len(pts)):
                (x0, z0), (x1, z1) = pts[k], pts[(k + 1) % len(pts)]
                rails.append((x0, z0, x1, z1))
                m = max(1, int(math.hypot(x1 - x0, z1 - z0) / 7))
                for j in range(m):
                    u = j / m
                    posts.append((x0 + (x1 - x0) * u, z0 + (z1 - z0) * u) * 2)
        out["fence_rails"] = np.array(rails, dtype=float).reshape(-1, 4)
        out["fence_posts"] = np.array(posts, dtype=float).reshape(-1, 4)
        out["fence_mid"] = np.array([(p[1], p[2]) for p in sc.props if p[0] == "fence"], dtype=float).reshape(-1, 2)
        out["rlights"] = np.array([(p[1], p[2]) for p in sc.props if p[0] == "runway_light"],
                                  dtype=float).reshape(-1, 2)
        segs, smid = [], []
        for pts, crowd, opts in sc.stands:
            for k in range(len(pts) - 1):
                (f0, b0), (f1, b1) = pts[k], pts[k + 1]
                segs.append((f0, b0, f1, b1, np.array(crowd[k], dtype=float).reshape(-1, 4), opts))
                smid.append(((f0[0] + b1[0]) / 2, (f0[1] + b1[1]) / 2))
        out["stand_segs"] = segs
        out["stand_mid"] = np.array(smid, dtype=float).reshape(-1, 2)
        info = []
        for pts, key in sc.decals:
            xs = [p[0] for p in pts]
            zs = [p[1] for p in pts]
            info.append((pts, key, min(xs), min(zs), max(xs), max(zs)))
        out["decal_info"] = info
        rows = []                        # crop rows across the fields
        for cx, cz, ux, uz, hu, hv, kind in sc.fields:
            vx, vz = -uz, ux
            k = -hv + 5
            while k < hv - 2:
                rows.append((cx - ux * (hu - 2) + vx * k, cz - uz * (hu - 2) + vz * k,
                             cx + ux * (hu - 2) + vx * k, cz + uz * (hu - 2) + vz * k))
                k += 5.5
        out["crop_rows"] = np.array(rows, dtype=float).reshape(-1, 4)
        if sc.sea:
            out["shore"] = np.array(sc.sea, dtype=float)
            rnd = random.Random(9)
            g = []
            for _ in range(700):
                x, z = sc.sea[rnd.randrange(len(sc.sea))]
                d = rnd.random() ** 1.7 * 650 + 5
                g.append((x + rnd.uniform(-12, 12), z - d, rnd.uniform(0, 6.3), rnd.uniform(0.6, 1.8)))
            out["glints"] = np.array(g, dtype=float)
        else:
            out["shore"] = None
            pts = getattr(sc, "glint_pts", None)
            out["glints"] = np.array(pts, dtype=float).reshape(-1, 4) if pts else np.zeros((0, 4))
        return out

    @staticmethod
    def _rock_geometry(b):
        pts = b.poly
        n = len(pts)
        faces = []
        rr = random.Random(b.seed)
        r = min(b.hu, b.hv)
        top_c = (b.cx + rr.uniform(-0.3, 0.3) * r, b.y1, b.cz + rr.uniform(-0.3, 0.3) * r)   # the peak
        for i in range(n):
            x0, z0, h0 = pts[i]
            x1, z1, h1 = pts[(i + 1) % n]
            ex, ez = x1 - x0, z1 - z0
            ln = math.hypot(ex, ez) or 1.0
            nrm = (ez / ln, 0.0, -ex / ln)
            if nrm[0] * (x0 - b.cx) + nrm[2] * (z0 - b.cz) < 0:      # outward
                nrm = (-nrm[0], 0.0, -nrm[2])
            faces.append(["side", [(x0, 0.0, z0), (x1, 0.0, z1), (x1, h1, z1), (x0, h0, z0)], nrm, None])
            # top: a triangle up to the peak
            a, c = (x0, h0, z0), (x1, h1, z1)
            ux_, uy_, uz_ = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            vx_, vy_, vz_ = top_c[0] - a[0], top_c[1] - a[1], top_c[2] - a[2]
            nx, ny, nz = uy_ * vz_ - uz_ * vy_, uz_ * vx_ - ux_ * vz_, ux_ * vy_ - uy_ * vx_
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            if ny < 0:
                nx, ny, nz = -nx, -ny, -nz
            faces.append(["top", [a, c, top_c], (nx / ln, ny / ln, nz / ln), None])
        return faces

    @staticmethod
    def _box_geometry(b):
        """Faces of a box in world space: [name, points, normal, windows or None]."""
        if b.poly:
            return Renderer._rock_geometry(b)
        ux, uz = b.ux, b.uz
        vx, vz = -uz, ux
        y0, y1 = b.y0, b.y1

        def P(su, sv, y):
            return (b.cx + ux * b.hu * su + vx * b.hv * sv, y, b.cz + uz * b.hu * su + vz * b.hv * sv)

        faces = [
            ["u+", [P(1, -1, y0), P(1, 1, y0), P(1, 1, y1), P(1, -1, y1)], (ux, 0.0, uz), None],
            ["u-", [P(-1, 1, y0), P(-1, -1, y0), P(-1, -1, y1), P(-1, 1, y1)], (-ux, 0.0, -uz), None],
            ["v+", [P(-1, 1, y0), P(1, 1, y0), P(1, 1, y1), P(-1, 1, y1)], (vx, 0.0, vz), None],
            ["v-", [P(1, -1, y0), P(-1, -1, y0), P(-1, -1, y1), P(1, -1, y1)], (-vx, 0.0, -vz), None],
        ]
        if b.style in ("office", "flat", "glass") and y1 - y0 > 3:
            step_c = {"office": 2.7, "flat": 3.4, "glass": 1.6}[b.style]
            for fi, f in enumerate(faces):
                a, c = f[1][0], f[1][1]
                width = math.dist((a[0], a[2]), (c[0], c[2]))
                cols = max(1, int((width - 1.5) / step_c))
                if b.style == "glass":
                    ys = np.array([(y0 + y1) / 2])
                else:
                    ys = y0 + 2.0 + np.arange(max(1, int((y1 - y0 - 2.4) / 3.4))) * 3.4
                us = 0.05 + 0.9 * (np.arange(cols) + 0.5) / cols
                U, Y = np.meshgrid(us, ys)
                U, Y = U.ravel(), Y.ravel()
                X = a[0] + (c[0] - a[0]) * U
                Z = a[2] + (c[2] - a[2]) * U
                idx = np.arange(len(U), dtype=np.int64)
                h = ((idx * 2654435761 + (b.seed % 100003) * 97 + fi * 7919) % 1000) / 1000.0
                f[3] = (np.stack([X, Y, Z], axis=1), h, ys)
        if b.roof > 0:                   # pitched roof along u, gables at the u ends
            r = y1 + b.roof
            ln = math.hypot(b.roof, b.hv)
            faces.append(["roof+", [P(-1, 1, y1), P(1, 1, y1), P(1, 0, r), P(-1, 0, r)],
                          (vx * b.roof / ln, b.hv / ln, vz * b.roof / ln), None])
            faces.append(["roof-", [P(1, -1, y1), P(-1, -1, y1), P(-1, 0, r), P(1, 0, r)],
                          (-vx * b.roof / ln, b.hv / ln, -vz * b.roof / ln), None])
            faces.append(["gable+", [P(1, -1, y1), P(1, 1, y1), P(1, 0, r)], (ux, 0.0, uz), None])
            faces.append(["gable-", [P(-1, 1, y1), P(-1, -1, y1), P(-1, 0, r)], (-ux, 0.0, -uz), None])
        else:
            faces.append(["top", [P(-1, -1, y1), P(1, -1, y1), P(1, 1, y1), P(-1, 1, y1)], (0.0, 1.0, 0.0), None])
        if y0 > 0.05:
            faces.append(["bot", [P(-1, 1, y0), P(1, 1, y0), P(1, -1, y0), P(-1, -1, y0)], (0.0, -1.0, 0.0), None])
        return faces

    def _env_colours(self):
        """Colours for the setting, from the surface's palette (so night, snow, rain... all fit)."""
        th = self.th
        g, road, haze = th["ground"], th["road"], th["haze"]
        night = th["night"]
        light = haze[0] > 150
        white = (255, 255, 255)
        self.sea_col = blend(haze, th["mount_far"], 0.55) if not night else (5, 5, 5)
        if light:
            self.sea_col = blend(haze, (60, 60, 60), 0.28)
        self.glint_col = blend(self.sea_col, white, 0.7 if not night else 0.35)
        self.decal_col = {
            "sand": blend(g, white, 0.06 if night else (0.3 if not light else 0.32)),
            "wet": blend(blend(g, white, 0.2), self.sea_col, 0.6),
            "runway": blend(road, (0, 0, 0), 0.15),
            "taxi": blend(road, (0, 0, 0), 0.08),
            "mark": blend(th["line"] or white, road, 0.1) if th["line"] else blend(white, road, 0.4),
            "apron": blend(road, white, 0.08),
            "pit": blend(road, white, 0.04),
            "field_a": blend(g, white, 0.05 if night else 0.15),
            "field_b": blend(g, (0, 0, 0), 0.25),
            "sea": self.sea_col,
            "dune": blend(g, white, 0.05 if night else (0.24 if not light else 0.28)),
        }
        sf = th["struct_fill"]
        self.bld_col = blend(sf, haze, 0.22) if not night else (16, 16, 16)
        self.win_lit = 0.42 if night else (0.22 if th["sun"] == "striped" else (0.14 if th.get("rain") else 0.0))
        self.win_dark = blend(self.bld_col, (0, 0, 0), 0.45) if not light else blend(self.bld_col, (0, 0, 0), 0.32)
        self.win_day = blend(self.bld_col, white, 0.25) if not light else blend(self.bld_col, (0, 0, 0), 0.4)
        conc = blend(th["barrier"][0], th["barrier"][1], 0.42)
        self.wall_cols = (conc, th["barrier"][0])
        self.metal = blend(th["barrier"][0], haze, 0.25)
        self.white_ish = blend(white, haze, 0.15) if not night else (60, 60, 60)
        if light:
            self.rock = (blend(g, (0, 0, 0), 0.42), blend(g, (0, 0, 0), 0.7))
        else:
            self.rock = (blend(g, (255, 255, 255), 0.16 if not night else 0.06),
                         blend(g, (255, 255, 255), 0.4 if not night else 0.15))

    def _glow(self, r, v):
        """Soft additive light: a radial falloff of brightness v (0-255), radius r px."""
        rb = max(2, int(round(1.18 ** round(math.log(max(r, 2)) / math.log(1.18)))))   # ~18% steps
        vb = max(8, int(v) // 32 * 32)
        key = (rb, vb)
        img = self.glows.get(key)
        if img is None:
            if len(self.glows) > 300:
                self.glows.clear()
            size = rb * 2 + 2
            yy, xx = np.mgrid[0:size, 0:size]
            d = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5) / rb
            a = (np.clip(1 - d, 0, 1) ** 2.2 * vb).astype(np.uint8)
            img = pygame.surfarray.make_surface(np.repeat(a.T[:, :, None], 3, axis=2))
            self.glows[key] = img
        return img

    def glow(self, pos, r, v):
        img = self._glow(r, v)
        self.screen.blit(img, (pos[0] - img.get_width() // 2, pos[1] - img.get_height() // 2),
                         special_flags=pygame.BLEND_ADD)

    # ----------------------------------------------------------- flat ground shapes
    def _ground_y(self, cam, d):
        """Screen y of flat ground at camera depth d."""
        return cam.horizon + cam.focal * cam.y / (cam.cp * max(d, 0.01))

    def _flat(self, cam, pts_xz, col, dd):
        """Fill a ground polygon, fogged in bands by distance so big shapes fade properly."""
        to_cam = cam.to_cam
        cpts = [to_cam(x, 0.0, z) for x, z in pts_xz]
        dmin = min(p[2] for p in cpts)
        dmax = max(p[2] for p in cpts)
        if dmax < NEAR or dmin > dd * 1.6:
            return
        if dmin < NEAR:
            cpts = clip_poly(cpts)
            if len(cpts) < 3:
                return
            dmin = NEAR
        focal = cam.focal
        hW, hH = W / 2, H / 2
        sp = [(hW + x / d * focal, hH - y / d * focal) for x, y, d in cpts]
        th = self.th
        f0, f1 = th["fog_start"], th["fog_end"]
        if dmax <= f0 or dmin >= f1 * 1.3:
            fillpoly(self.screen, self.fog(col, (dmin + dmax) / 2), sp)
            return
        # bands of equal fog: split the screen polygon at the rows where depth crosses steps
        lo, hi = max(dmin, f0), min(dmax, f1 * 1.3)
        span = (hi - lo) / (f1 - f0)
        nb = max(2, min(6, int(span * 7) + 1))
        steps = [dmin] + [lo + (hi - lo) * k / nb for k in range(1, nb)] + [dmax]
        ys = [self._ground_y(cam, d) for d in steps]
        for k in range(len(steps) - 1):
            ya, yb = ys[k + 1], ys[k]          # farther = higher on screen
            band = sp
            band = _clip_edge(band, 1, ya - 0.5, True)
            if len(band) < 3:
                continue
            band = _clip_edge(band, 1, yb + 0.5, False)
            if len(band) >= 3:
                fillpoly(self.screen, self.fog(col, (steps[k] + steps[k + 1]) / 2), band)

    def draw_decals(self, cam, dd):
        """Sea, beach, runway, fields... on the ground, before the road goes over them."""
        if self.shore is not None:
            self.draw_sea(cam, dd)
        self._decal_shapes(cam, dd)
        if len(self.glints) and self.shore is None and self.q.get("detail", True):
            self._glints(cam, dd)

    def _decal_shapes(self, cam, dd):
        if not self.decal_info:
            return
        x0, x1, z0, z1 = cam.x - dd * 1.4, cam.x + dd * 1.4, cam.z - dd * 1.4, cam.z + dd * 1.4
        cols = self.decal_col
        for pts, key, mnx, mnz, mxx, mxz in self.decal_info:
            if mxx < x0 or mnx > x1 or mxz < z0 or mnz > z1:
                continue
            if len(pts) > 40:                  # long beaches: only the stretch near the camera
                pts = [p for p in pts if abs(p[0] - cam.x) < dd * 1.6]
                if len(pts) < 3:
                    continue
            self._flat(cam, pts, cols[key], dd)
        if len(self.crop_rows) and not self.th["night"] and self.q.get("detail", True):
            self._crop_rows(cam)

    def _segments(self, cam, segs, y0, y1, lim):
        """Project world line segments (x0, z0, x1, z1) at heights y0/y1 in one pass; returns
        [(xa, ya, xb, yb, depth)] for the ones fully in front of the camera, within lim."""
        if not len(segs):
            return []
        ca, sa, cp, sp, focal = cam.ca, cam.sa, cam.cp, cam.sp, cam.focal
        dxa, dza = segs[:, 0] - cam.x, segs[:, 1] - cam.z
        dxb, dzb = segs[:, 2] - cam.x, segs[:, 3] - cam.z
        fa, fb = dxa * ca + dza * sa, dxb * ca + dzb * sa
        da = fa * cp - (y0 - cam.y) * sp
        db = fb * cp - (y1 - cam.y) * sp
        ok = (da > NEAR + 0.5) & (db > NEAR + 0.5) & (da < lim) & (db < lim)
        if not ok.any():
            return []
        da, db = da[ok], db[ok]
        xa = W / 2 + (dxa * sa - dza * ca)[ok] / da * focal
        xb = W / 2 + (dxb * sa - dzb * ca)[ok] / db * focal
        ya = H / 2 - (fa[ok] * sp + (y0 - cam.y) * cp) / da * focal
        yb = H / 2 - (fb[ok] * sp + (y1 - cam.y) * cp) / db * focal
        return list(zip(xa.tolist(), ya.tolist(), xb.tolist(), yb.tolist(), ((da + db) / 2).tolist()))

    def _crop_rows(self, cam):
        a = self.crop_rows
        mx, mz = (a[:, 0] + a[:, 2]) / 2 - cam.x, (a[:, 1] + a[:, 3]) / 2 - cam.z
        near = (np.abs(mx) < 130) & (np.abs(mz) < 130)
        if not near.any():
            return
        col = blend(self.decal_col["field_b"], (0, 0, 0), 0.25)
        s = self.screen
        fog, line = self.fog, pygame.draw.line
        for xa, ya, xb, yb, d in self._segments(cam, a[near], 0.02, 0.02, 160):
            line(s, fog(col, d), (xa, ya), (xb, yb), 1)

    def draw_sea(self, cam, dd):
        sh = self.shore
        sel = sh[np.abs(sh[:, 0] - cam.x) < 2600]
        if len(sel) < 2:
            return
        far = float(sh[:, 1].min()) - 5000
        pts = [tuple(p) for p in sel.tolist()] + [(float(sel[-1, 0]), far), (float(sel[0, 0]), far)]
        self._flat(cam, pts, self.sea_col, dd * 3)
        if self.q.get("detail", True):
            self._glints(cam, dd)
        self._surf(cam, dd)

    def _glints(self, cam, dd):
        """Short bright dashes on the water that come and go."""
        s = self.screen
        t = self.anim_t
        g = self.glints
        dx, dz = g[:, 0] - cam.x, g[:, 1] - cam.z
        f = dx * cam.ca + dz * cam.sa
        D = f * cam.cp + cam.y * cam.sp
        ok = (D > 3) & (D < dd * 2.2)
        if ok.any():
            X = (dx * cam.sa - dz * cam.ca)[ok]
            U = (f * cam.sp - cam.y * cam.cp)[ok]
            Dk = D[ok]
            b = 0.5 + 0.5 * np.sin(t * 1.7 + g[ok, 2])
            show = b > 0.45
            focal = cam.focal
            sx = (W / 2 + X / Dk * focal)[show].tolist()
            sy = (H / 2 - U / Dk * focal)[show].tolist()
            ln = np.maximum(1.5, g[ok, 3] * focal / Dk * (b * 3.2))[show].tolist()
            ds = Dk[show].tolist()
            fog = self.fog
            gc = self.glint_col
            line = pygame.draw.line
            for x, y, l, d in zip(sx, sy, ln, ds):
                if -10 < x < W + 10:
                    line(s, fog(gc, d), (x - l, y), (x + l, y), 1)

    def _surf(self, cam, dd):
        """A white line washing up and down the beach."""
        s = self.screen
        t = self.anim_t
        sh = self.shore
        near = sh[np.abs(sh[:, 0] - cam.x) < min(dd, 300)]
        if len(near) > 1:
            wave = 2.2 + 1.6 * math.sin(t * 0.9)
            col = blend(self.glint_col, (255, 255, 255), 0.5)
            prev = None
            for x, z in near.tolist():
                p = cam.to_cam(x, 0.03, z + wave + 0.8 * math.sin(x * 0.05 + t * 1.3))
                if prev is not None:
                    ln = clip_line(prev, p)
                    if ln:
                        d = (ln[0][2] + ln[1][2]) / 2
                        pygame.draw.line(s, self.fog(col, d), cam.project(ln[0]), cam.project(ln[1]),
                                         2 if d < 60 else 1)
                prev = p

    def draw_low(self, cam, dd):
        """Runway lights and field fences: low and thin, drawn before the sorted objects."""
        s = self.screen
        if len(self.rlights) and self.th["night"]:
            a = self.rlights
            dx, dz = a[:, 0] - cam.x, a[:, 1] - cam.z
            f = dx * cam.ca + dz * cam.sa
            D = f * cam.cp + (cam.y - 0.3) * cam.sp
            ok = (D > 2) & (D < 600)
            if ok.any():
                focal = cam.focal
                X = (dx * cam.sa - dz * cam.ca)[ok]
                U = (f * cam.sp - (cam.y - 0.3) * cam.cp)[ok]
                for x, y, d in zip((W / 2 + X / D[ok] * focal).tolist(), (H / 2 - U / D[ok] * focal).tolist(),
                                   D[ok].tolist()):
                    r = clamp(0.35 * focal / d, 1.0, 5)
                    pygame.draw.circle(s, (230, 230, 230), (x, y), r)
                    if d < 250:
                        self.glow((x, y), r * 5, 60)
        if len(self.fence_rails) and self.q.get("detail", True):
            col = self.th["tree_line"]
            fog, line = self.fog, pygame.draw.line
            r = self.fence_rails
            near = (np.abs((r[:, 0] + r[:, 2]) / 2 - cam.x) < 170) & (np.abs((r[:, 1] + r[:, 3]) / 2 - cam.z) < 170)
            if near.any():
                for y in (0.55, 1.05):
                    for xa, ya, xb, yb, d in self._segments(cam, r[near], y, y, 140):
                        line(s, fog(col, d), (xa, ya), (xb, yb), 1)
                p = self.fence_posts
                near = (np.abs(p[:, 0] - cam.x) < 110) & (np.abs(p[:, 1] - cam.z) < 110)
                if near.any():
                    for xa, ya, xb, yb, d in self._segments(cam, p[near], 0.0, 1.2, 110):
                        line(s, fog(col, d), (xa, ya), (xb, yb), 1)

    # ----------------------------------------------------------- buildings
    def _prep_boxes(self, cam, sel, deps):
        """Camera space for every building vertex, which faces look at the camera, and the
        windows of the nearby buildings: a few numpy passes instead of thousands of calls."""
        ca, sa, cp, sp, focal = cam.ca, cam.sa, cam.cp, cam.sp, cam.focal
        V = self.bx_verts
        dx, dy, dz = V[:, 0] - cam.x, V[:, 1] - cam.y, V[:, 2] - cam.z
        f = dx * ca + dz * sa
        X = dx * sa - dz * ca
        U = f * sp + dy * cp
        D = f * cp - dy * sp
        Ds = np.maximum(D, NEAR)
        self._bv = (X.tolist(), U.tolist(), D.tolist(), (W / 2 + X / Ds * focal).tolist(),
                    (H / 2 - U / Ds * focal).tolist())
        fn, fp = self.bx_fn, self.bx_fp
        self._bfv = ((fn[:, 0] * (cam.x - fp[:, 0]) + fn[:, 1] * (cam.y - fp[:, 1])
                      + fn[:, 2] * (cam.z - fp[:, 2])) > 0).tolist()
        # windows: lit ones within sight after dark, the dark panes up close by day
        self._win = {}
        if not len(self.win_hash) or not self.q.get("detail", True):
            return
        lit = self.win_lit
        night_glass = self.th["night"] or self.th["sun"] == "striped"
        lim = 240 if (lit > 0 or night_glass) else 110
        ranges = []
        for bi, d in zip(sel.tolist(), deps.tolist()):
            if d < lim and self.bx_win[bi]:
                st = self.scenery.boxes[bi].style
                if st == "glass" and not night_glass:
                    continue
                if lit <= 0 and st == "office":
                    continue                   # daytime office glass: floor lines instead
                ranges.extend(self.bx_win[bi])
        if not ranges:
            return
        idx = np.concatenate([np.arange(a, b) for _, a, b in ranges])
        P = self.win_pts[idx]
        hsh = self.win_hash[idx]
        dx, dy, dz = P[:, 0] - cam.x, P[:, 1] - cam.y, P[:, 2] - cam.z
        f = dx * ca + dz * sa
        D = f * cp - dy * sp
        thr = np.empty(len(idx))
        pos = 0
        for fid, a, b in ranges:
            n_ = b - a
            thr[pos:pos + n_] = lit if lit > 0 else 2.0
            pos += n_
        # glass cabs (control tower) are fully lit at night
        mask = (D > NEAR + 0.5) & (hsh < thr)
        keep = np.flatnonzero(mask)
        Dk = D[keep]
        sx = (W / 2 + (dx * sa - dz * ca)[keep] / Dk * focal).tolist()
        sy = (H / 2 - (f * sp + dy * cp)[keep] / Dk * focal).tolist()
        hv = hsh[keep].tolist()
        bounds = np.cumsum([0] + [b - a for _, a, b in ranges])
        cut = np.searchsorted(keep, bounds).tolist()
        for k, (fid, a, b) in enumerate(ranges):
            lo, hi = cut[k], cut[k + 1]
            if hi > lo:
                self._win[fid] = (sx, sy, hv, lo, hi)

    def _prep_walls(self, cam, sel):
        ca, sa, cp, sp = cam.ca, cam.sa, cam.cp, cam.sp
        A = self.wall_pts[sel]
        out = {}
        dxa, dza = A[:, 0] - cam.x, A[:, 1] - cam.z
        dxb, dzb = A[:, 2] - cam.x, A[:, 3] - cam.z
        h = A[:, 4]
        fa, fb = dxa * ca + dza * sa, dxb * ca + dzb * sa
        xa, xb = dxa * sa - dza * ca, dxb * sa - dzb * ca
        ya, yb = fa * sp - cam.y * cp, fb * sp - cam.y * cp
        da, db = fa * cp + cam.y * sp, fb * cp + cam.y * sp
        rows = np.stack([xa, ya, da, xb, yb, db, h * cp, -h * sp], axis=1).tolist()
        for k, r in zip(sel.tolist(), rows):
            out[k] = r
        self._wc = out

    def draw_box(self, cam, bi, depth):
        b = self.scenery.boxes[bi]
        s = self.screen
        th = self.th
        to_cam, project = cam.to_cam, cam.project
        fog = self.fog
        st = b.style
        if st == "rock":
            base = self.rock[0]
        elif st in ("board", "screen", "sign"):
            base = blend(th["struct_fill"], (0, 0, 0), 0.55)
        elif st == "glass":
            base = blend(self.bld_col, (255, 255, 255), 0.25) if not th["night"] else (120, 120, 120)
        else:
            base = self.bld_col
        k = b.shade
        base = (min(255, int(base[0] * k)), min(255, int(base[1] * k)), min(255, int(base[2] * k)))
        line_col = fog(self.rock[1] if st == "rock" else th["struct_line"], depth)
        outline = depth < (80 if st == "rock" else 150)
        Xl, Ul, Dl, SXl, SYl = self._bv
        vis = self._bfv
        focal = cam.focal
        hW, hH = W / 2, H / 2
        for name, idx, n, win, fid, pts in self.box_faces[bi]:
            if not vis[fid]:
                continue
            whole = min(Dl[i] for i in idx) >= NEAR
            if whole:
                sp = [(SXl[i], SYl[i]) for i in idx]
            else:
                cq = clip_poly([(Xl[i], Ul[i], Dl[i]) for i in idx])
                if len(cq) < 3:
                    continue
                sp = [(hW + x / d * focal, hH - y / d * focal) for x, y, d in cq]
            lum = 0.58 + 0.42 * max(0.0, n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2])
            if name.startswith("roof") and th["snow"]:
                fc = (235, 235, 235)
            elif name == "top" and th["snow"] and b.y0 == 0:
                fc = (235, 235, 235) if st == "rock" else (225, 225, 225)
            else:
                fc = (int(base[0] * lum), int(base[1] * lum), int(base[2] * lum))
            fillpoly(s, fog(fc, depth), sp)
            if win is not None:
                self._windows(cam, b, pts, win, depth, fc, fid)
            if name == b.label_face and b.label and depth < 260:
                self._door_marks(cam, b, pts, depth, fc)
                if whole:                          # whole face in view: room for the lettering
                    text = self.live_text if (st == "screen" and self.live_text) else b.label
                    self._label(cam, sp, text, fc, depth, n, pts)
            elif st in ("pit", "hangar", "barn") and name in ("v+", "v-") and depth < 160:
                self._door_marks(cam, b, pts, depth, fc)
            if outline:
                pygame.draw.polygon(s, line_col, sp, 1)
        if b.antenna:
            a = to_cam(b.cx, b.y1, b.cz)
            c = to_cam(b.cx, b.y1 + 9, b.cz)
            if a[2] > NEAR and c[2] > NEAR:
                pa, pc = project(a), project(c)
                pygame.draw.line(s, line_col, pa, pc, 1)
                if (th["night"] or th["sun"] == "striped") and (self.anim_t * 0.8) % 1 < 0.5:
                    pygame.draw.circle(s, (255, 255, 255), pc, clamp(0.25 * cam.focal / c[2], 1, 4))
                    if th["night"]:
                        self.glow(pc, clamp(3 * cam.focal / c[2], 6, 30), 90)
        if st in ("board", "screen") and depth < 160:      # legs under the board
            for su in (-0.8, 0.8):
                x = b.cx + b.ux * b.hu * su
                z = b.cz + b.uz * b.hu * su
                ln = clip_line(to_cam(x, 0, z), to_cam(x, b.y0, z))
                if ln:
                    pygame.draw.line(s, line_col, project(ln[0]), project(ln[1]), max(1, int(0.2 * cam.focal / depth)))

    def _windows(self, cam, b, pts, win, depth, face_col, fid):
        cells, h, ys = win
        s = self.screen
        lit_frac = self.win_lit
        if b.style == "glass":
            lit_frac = 1.0 if self.th["night"] or self.th["sun"] == "striped" else 0.0
        if lit_frac <= 0 and b.style == "office":
            # daytime glass: a line along every floor
            if depth > 120 or not self.q.get("detail", True):
                return
            a, c = pts[0], pts[1]
            col = self.fog(self.win_day, depth)
            for y in ys.tolist():
                ln = clip_line(cam.to_cam(a[0], y + 1.2, a[2]), cam.to_cam(c[0], y + 1.2, c[2]))
                if ln:
                    pygame.draw.line(s, col, cam.project(ln[0]), cam.project(ln[1]), 1)
            return
        got = self._win.get(fid)
        if got is None:
            return
        sxa, sya, hva, lo, hi = got
        sx, sy, hv = sxa[lo:hi], sya[lo:hi], hva[lo:hi]
        if lit_frac > 0:
            col = (235, 235, 235) if self.th["night"] else blend((255, 255, 255), face_col, 0.25)
        else:
            col = self.win_dark
        focal = cam.focal
        wpx = 0.62 * focal / depth
        hpx = 0.85 * focal / depth
        rect = pygame.draw.rect
        fog = self.fog
        if wpx < 1.2:
            for x, y, v in zip(sx, sy, hv):
                c = fog(col if v < lit_frac * 0.7 else blend(col, face_col, 0.45), depth)
                s.set_at((int(x), int(y)), c)
            return
        cA = fog(col, depth)
        cB = fog(blend(col, face_col, 0.45), depth)
        cut = lit_frac * 0.7
        w2, h2 = wpx * 2, hpx * 2
        for x, y, v in zip(sx, sy, hv):
            rect(s, cA if v < cut else cB, (x - wpx, y - hpx, w2, h2))

    def _door_marks(self, cam, b, pts, depth, fc):
        """Garage doors along a pit building, a hangar door, a barn door."""
        s = self.screen
        a, c = pts[0], pts[1]
        col = self.fog(blend(fc, (0, 0, 0), 0.35), depth)
        tc, pr = cam.to_cam, cam.project
        if b.style == "pit":
            n = int(b.hu * 2 / 6)
            hgt = b.y0 + (b.y1 - b.y0) * 0.62
            for k in range(1, n):
                u = k / n
                x, z = a[0] + (c[0] - a[0]) * u, a[2] + (c[2] - a[2]) * u
                ln = clip_line(tc(x, b.y0, z), tc(x, hgt, z))
                if ln:
                    pygame.draw.line(s, col, pr(ln[0]), pr(ln[1]), 1)
            ln = clip_line(tc(a[0], hgt, a[2]), tc(c[0], hgt, c[2]))
            if ln:
                pygame.draw.line(s, col, pr(ln[0]), pr(ln[1]), 1)
        elif b.style in ("hangar", "barn"):
            u0, u1 = (0.12, 0.88) if b.style == "hangar" else (0.36, 0.64)
            top = b.y0 + (b.y1 - b.y0) * (0.8 if b.style == "hangar" else 0.7)
            q = [(a[0] + (c[0] - a[0]) * u0, b.y0 + 0.02, a[2] + (c[2] - a[2]) * u0),
                 (a[0] + (c[0] - a[0]) * u1, b.y0 + 0.02, a[2] + (c[2] - a[2]) * u1),
                 (a[0] + (c[0] - a[0]) * u1, top, a[2] + (c[2] - a[2]) * u1),
                 (a[0] + (c[0] - a[0]) * u0, top, a[2] + (c[2] - a[2]) * u0)]
            cq = clip_poly([tc(*p) for p in q])
            if len(cq) >= 3:
                sp = [pr(p) for p in cq]
                fillpoly(s, col, sp)
                if b.style == "barn" and len(sp) == 4 and depth < 90:
                    lc = self.fog(blend(fc, (255, 255, 255), 0.3), depth)
                    pygame.draw.line(s, lc, sp[0], sp[2], 1)
                    pygame.draw.line(s, lc, sp[1], sp[3], 1)

    def _label(self, cam, sp, text, fc, depth, n, pts):
        """Text on a face that's turned towards the camera (signs, the pits, hangars)."""
        cx = sum(p[0] for p in pts) / len(pts)
        cz = sum(p[2] for p in pts) / len(pts)
        vx, vz = cx - cam.x, cz - cam.z
        ln = math.hypot(vx, vz) or 1.0
        if -(n[0] * vx + n[2] * vz) / ln < 0.3:
            return
        xs = [p[0] for p in sp]
        ys = [p[1] for p in sp]
        w = min(W * 0.9, (max(xs) - min(xs)) * 0.84)
        h = min(H * 0.5, (max(ys) - min(ys)) * 0.55)
        if w < 14 or h < 5:
            return
        if self.label_font is None:
            path = Path(__file__).parent / "fonts" / "SairaCondensed-Bold.ttf"
            try:
                self.label_font = pygame.font.Font(str(path), 64)
            except (pygame.error, OSError, FileNotFoundError):
                self.label_font = pygame.font.SysFont(None, 64, bold=True)
        lum = fc[0]
        col = (18, 18, 18) if lum > 120 else (232, 232, 232)
        col = self.fog(col, depth)
        key = (text, col)
        base = self.label_cache.get(key)
        if base is None:
            if len(self.label_cache) > 200:
                self.label_cache.clear()
            base = self.label_font.render(text, True, col)
            self.label_cache[key] = base
        k = min(w / base.get_width(), h / base.get_height())
        tw, th_ = int(base.get_width() * k), int(base.get_height() * k)
        if tw < 6 or th_ < 4:
            return
        tw -= tw % 2
        skey = (text, col, tw)
        img = self.label_cache.get(skey)
        if img is None:
            img = pygame.transform.smoothscale(base, (tw, max(1, int(base.get_height() * tw / base.get_width()))))
            self.label_cache[skey] = img
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        self.screen.blit(img, (mx - img.get_width() / 2, my - img.get_height() / 2))

    # ----------------------------------------------------------- walls
    def draw_wall(self, cam, wi, depth):
        p0, p1, h, ci, fence = self.scenery.walls[wi][:5]
        tc = cam.to_cam
        xa, ya, da, xb, yb, db, uy, uz = self._wc[wi]
        a, b = (xa, ya, da), (xb, yb, db)
        at, bt = (xa, ya + uy, da + uz), (xb, yb + uy, db + uz)
        poly = [a, b, bt, at]
        if min(a[2], b[2], at[2], bt[2]) < NEAR:
            poly = clip_poly(poly)
            if len(poly) < 3:
                return
        s = self.screen
        lum = self.wall_lum[wi]
        c = self.wall_cols[ci]
        col = (int(c[0] * lum), int(c[1] * lum), int(c[2] * lum))
        fillpoly(s, self.fog(col, depth), [cam.project(p) for p in poly])
        if depth < 130:
            ln = clip_line(at, bt)
            if ln:
                top = blend(col, (255, 255, 255), 0.25) if ci == 0 else (30, 30, 30)
                pygame.draw.line(s, self.fog(top, depth), cam.project(ln[0]), cam.project(ln[1]),
                                 2 if depth < 40 else 1)
            if depth < 70:
                ln = clip_line(a, at)
                if ln:
                    pygame.draw.line(s, self.fog(blend(col, (0, 0, 0), 0.35), depth), cam.project(ln[0]),
                                     cam.project(ln[1]), 1)
        if fence and depth < 120:
            fc = self.fog(self.metal, depth)
            for y in (h + 1.6, h + 3.2, h + 4.6):
                ln = clip_line(tc(p0[0], y, p0[1]), tc(p1[0], y, p1[1]))
                if ln:
                    pygame.draw.line(s, fc, cam.project(ln[0]), cam.project(ln[1]), 1)
            ln = clip_line(at, tc(p0[0], h + 4.8, p0[1]))
            if ln:
                pygame.draw.line(s, fc, cam.project(ln[0]), cam.project(ln[1]), 2 if depth < 40 else 1)

    # ----------------------------------------------------------- props
    def draw_prop(self, cam, pi, depth):
        kind, x, z, data = self.prop_list[pi]
        if kind == "turbine":
            self._turbine(cam, x, z, data, depth)
        elif kind == "flood":
            self._flood(cam, x, z, data, depth)
        elif kind == "lighthouse":
            self._lighthouse(cam, x, z, data, depth)
        elif kind == "ferris":
            self._ferris(cam, x, z, data, depth)
        elif kind == "boat":
            self._boat(cam, x, z, data, depth)
        elif kind == "windsock":
            self._windsock(cam, x, z, data, depth)

    def _tri3(self, cam, pts, col, depth):
        cq = [cam.to_cam(*p) for p in pts]
        if min(p[2] for p in cq) < NEAR:
            cq = clip_poly(cq)
            if len(cq) < 3:
                return None
        sp = [cam.project(p) for p in cq]
        fillpoly(self.screen, self.fog(col, depth), sp)
        return sp

    def _pole(self, cam, x, z, y0, y1, w0, w1, col, depth):
        """A tapered vertical post as a screen-space trapezoid."""
        a, b = cam.to_cam(x, y0, z), cam.to_cam(x, y1, z)
        if a[2] < NEAR or b[2] < NEAR:
            return None
        pa, pb = cam.project(a), cam.project(b)
        f = cam.focal
        wa, wb = max(0.5, w0 * f / a[2]), max(0.5, w1 * f / b[2])
        fillpoly(self.screen, self.fog(col, depth), [(pa[0] - wa, pa[1]), (pa[0] + wa, pa[1]),
                                                     (pb[0] + wb, pb[1]), (pb[0] - wb, pb[1])])
        return pa, pb

    def _turbine(self, cam, x, z, data, depth):
        h, phase, _ = data
        th = self.th
        col = blend(self.white_ish, th["haze"], 0.1)
        top = self._pole(cam, x, z, 0, h, 1.3, 0.6, col, depth)
        if top is None:
            return
        wind = 0.7
        ax, az = math.cos(wind), math.sin(wind)          # rotor axis (into the wind)
        sx, sz = -az, ax                                 # in the rotor plane, horizontal
        hx, hz_ = x + ax * 1.6, z + az * 1.6
        self._tri3(cam, [(x - ax * 2.2, h - 0.7, z - az * 2.2), (x + ax * 2.2, h - 0.7, z + az * 2.2),
                         (x + ax * 2.2, h + 0.9, z + az * 2.2), (x - ax * 2.2, h + 0.9, z - az * 2.2)], col, depth)
        R = h * 0.46
        spin = phase + self.anim_t * 1.6
        for k in range(3):
            a = spin + k * 2.0944
            ca_, sa_ = math.cos(a), math.sin(a)
            px_, py_ = -sa_, ca_                          # across the blade, in the plane
            tip = (hx + sx * ca_ * R, h + sa_ * R, hz_ + sz * ca_ * R)
            r1 = (hx + sx * px_ * 0.7, h + py_ * 0.7, hz_ + sz * px_ * 0.7)
            r2 = (hx - sx * px_ * 0.7, h - py_ * 0.7, hz_ - sz * px_ * 0.7)
            mid = (hx + sx * ca_ * R * 0.3 + sx * px_ * 0.9, h + sa_ * R * 0.3 + py_ * 0.9,
                   hz_ + sz * ca_ * R * 0.3 + sz * px_ * 0.9)
            self._tri3(cam, [r1, mid, tip, r2], col, depth)
        if th["night"] and (self.anim_t * 0.7 + x) % 1 < 0.5:
            pc = cam.to_cam(x, h + 1.2, z)
            if pc[2] > NEAR:
                p = cam.project(pc)
                pygame.draw.circle(self.screen, (230, 230, 230), p, clamp(0.3 * cam.focal / pc[2], 1, 4))
                self.glow(p, clamp(4 * cam.focal / pc[2], 5, 26), 80)

    def _flood(self, cam, x, z, data, depth):
        h, face = data
        th = self.th
        s = self.screen
        pole_col = blend(th["struct_fill"], th["struct_line"], 0.4)
        if self._pole(cam, x, z, 0, h, 0.45, 0.3, pole_col, depth) is None:
            return
        fx, fz = math.cos(face), math.sin(face)
        sx, sz = -fz, fx
        cx, cz = x + fx * 0.6, z + fz * 0.6
        corners = [(cx - sx * 3.4, h - 1.5, cz - sz * 3.4), (cx + sx * 3.4, h - 1.5, cz + sz * 3.4),
                   (cx + sx * 3.4, h + 1.6, cz + sz * 3.4), (cx - sx * 3.4, h + 1.6, cz - sz * 3.4)]
        front = fx * (cam.x - cx) + fz * (cam.z - cz) > 0
        sp = self._tri3(cam, corners, blend(th["struct_fill"], (0, 0, 0), 0.3), depth)
        if not sp or not front:
            return
        lit = th["night"] or th.get("rain") or th["sun"] == "striped"
        lamp = (255, 255, 255) if lit else blend(self.metal, (255, 255, 255), 0.3)
        for i in range(4):
            for j in range(2):
                u = -2.55 + i * 1.7
                v = h - 0.75 + j * 1.5
                p = cam.to_cam(cx + sx * u + fx * 0.1, v, cz + sz * u + fz * 0.1)
                if p[2] > NEAR:
                    pp = cam.project(p)
                    r = clamp(0.55 * cam.focal / p[2], 1, 9)
                    pygame.draw.circle(s, lamp if lit else self.fog(lamp, depth), pp, r)
        if lit:
            c = cam.to_cam(cx, h, cz)
            if c[2] > NEAR:
                self.glow(cam.project(c), clamp(9 * cam.focal / c[2], 14, 120), 120 if th["night"] else 70)

    def _lighthouse(self, cam, x, z, data, depth):
        h = data[0]
        th = self.th
        s = self.screen
        base = cam.to_cam(x, 0, z)
        if base[2] < NEAR:
            return
        f = cam.focal
        white = self.white_ish
        dark = blend(th["struct_fill"], (0, 0, 0), 0.4)
        bands = 6
        for k in range(bands):                       # tapered tower in black and white bands
            y0, y1 = h * k / bands, h * (k + 1) / bands
            a, b = cam.to_cam(x, y0, z), cam.to_cam(x, y1, z)
            if a[2] < NEAR or b[2] < NEAR:
                return
            pa, pb = cam.project(a), cam.project(b)
            w0 = (2.6 - 1.1 * y0 / h) * f / a[2]
            w1 = (2.6 - 1.1 * y1 / h) * f / b[2]
            fillpoly(s, self.fog(white if k % 2 == 0 else dark, depth),
                     [(pa[0] - w0, pa[1]), (pa[0] + w0, pa[1]), (pb[0] + w1, pb[1]), (pb[0] - w1, pb[1])])
        g = cam.to_cam(x, h, z)
        pg = cam.project(g)
        wg = 2.2 * f / g[2]
        pygame.draw.rect(s, self.fog(dark, depth), (pg[0] - wg, pg[1] - 0.5 * f / g[2], wg * 2, 0.7 * f / g[2]))
        lt = cam.to_cam(x, h + 2.4, z)
        pl = cam.project(lt)
        wl = 1.2 * f / lt[2]
        on = th["night"] or th.get("rain") or th["sun"] == "striped"
        pygame.draw.rect(s, (250, 250, 250) if on else self.fog(blend(white, dark, 0.3), depth),
                         (pl[0] - wl, pl[1] - wl, wl * 2, wl * 2.2))
        cap = cam.project(cam.to_cam(x, h + 4.4, z))
        fillpoly(s, self.fog(dark, depth), [(pl[0] - wl * 1.3, pl[1] - wl), (pl[0] + wl * 1.3, pl[1] - wl), cap])
        if on:
            self.glow(pl, clamp(6 * f / lt[2], 12, 80), 150)
            # the rotating beam sweeping across the bay
            a = self.anim_t * 0.8
            dxb, dzb = math.cos(a), math.sin(a)
            px_, pz_ = -dzb, dxb
            tip = (x + dxb * 220, h + 2.4, z + dzb * 220)
            poly = [(x + px_ * 0.6, h + 2.4, z + pz_ * 0.6), (tip[0] + px_ * 22, tip[1], tip[2] + pz_ * 22),
                    (tip[0] - px_ * 22, tip[1], tip[2] - pz_ * 22), (x - px_ * 0.6, h + 2.4, z - pz_ * 0.6)]
            cq = clip_poly([cam.to_cam(*p) for p in poly])
            if len(cq) >= 3:
                self.beams.append(([cam.project(p) for p in cq], 34 if th["night"] else 22))

    def _ferris(self, cam, x, z, data, depth):
        R, facing = data
        th = self.th
        s = self.screen
        cy = R + 4.0
        sx, sz = math.cos(facing), math.sin(facing)
        nx, nz = -sz, sx
        col = self.fog(blend(self.white_ish, th["haze"], 0.15), depth)
        tc, pr = cam.to_cam, cam.project
        c = tc(x, cy, z)
        if c[2] < NEAR:
            return
        pc = pr(c)
        for sd in (-1, 1):                              # A-frame legs
            for lg in (-1, 1):
                ln = clip_line(tc(x + sx * R * 0.5 * lg + nx * 3 * sd, 0, z + sz * R * 0.5 * lg + nz * 3 * sd), c)
                if ln:
                    pygame.draw.line(s, col, pr(ln[0]), pr(ln[1]), max(1, int(0.3 * cam.focal / depth)))
        spin = self.anim_t * 0.1 + facing
        rim = []
        for k in range(24):
            a = spin + k * math.pi / 12
            p = tc(x + sx * math.cos(a) * R, cy + math.sin(a) * R, z + sz * math.cos(a) * R)
            if p[2] < NEAR:
                return
            rim.append(pr(p))
        pygame.draw.lines(s, col, True, rim, 2 if depth < 150 else 1)
        lit = th["night"] or th["sun"] == "striped"
        for k in range(0, 24, 2):
            pygame.draw.line(s, col, pc, rim[k], 1)
            gx, gy = rim[k]
            cw = clamp(0.9 * cam.focal / depth, 1, 10)
            pygame.draw.rect(s, col, (gx - cw, gy, cw * 2, cw * 1.6))
            if lit:
                pygame.draw.circle(s, (240, 240, 240), (gx, gy), clamp(0.2 * cam.focal / depth, 1, 3))

    def _boat(self, cam, x, z, data, depth):
        phase, scale = data
        t = self.anim_t
        x = x + math.sin(t * 0.05 + phase) * 30
        bob = math.sin(t * 1.3 + phase) * 0.25
        b = cam.to_cam(x, bob, z)
        if b[2] < NEAR:
            return
        f = cam.focal / b[2]
        p = cam.project(b)
        s = self.screen
        w = 4.0 * scale * f
        hull = [(p[0] - w, p[1] - 1.1 * scale * f), (p[0] + w * 1.1, p[1] - 1.1 * scale * f),
                (p[0] + w * 0.75, p[1]), (p[0] - w * 0.8, p[1])]
        fillpoly(s, self.fog(blend(self.th["struct_fill"], (0, 0, 0), 0.3), depth), hull)
        mast = (p[0] + w * 0.05, p[1] - 11 * scale * f)
        sail = [(mast[0], mast[1]), (mast[0], p[1] - 1.6 * scale * f), (p[0] - w * 0.85, p[1] - 1.6 * scale * f)]
        fillpoly(s, self.fog(self.white_ish, depth), sail)
        jib = [(mast[0] + 1, mast[1] + 1.2 * f), (mast[0] + 1, p[1] - 1.6 * scale * f), (p[0] + w, p[1] - 1.6 * scale * f)]
        fillpoly(s, self.fog(blend(self.white_ish, self.th["haze"], 0.25), depth), jib)

    def _windsock(self, cam, x, z, data, depth):
        top = self._pole(cam, x, z, 0, 7, 0.12, 0.1, self.metal, depth)
        if top is None:
            return
        wind = 0.7 + 0.15 * math.sin(self.anim_t * 0.7)
        s = self.screen
        segs = []
        for k in range(5):
            d = k * 1.1
            p = cam.to_cam(x + math.cos(wind) * d, 6.8 - k * 0.12, z + math.sin(wind) * d)
            if p[2] < NEAR:
                return
            segs.append((cam.project(p), (0.55 - k * 0.07) * cam.focal / p[2]))
        for k in range(4):
            (a, ra), (b, rb) = segs[k], segs[k + 1]
            fillpoly(s, self.fog((240, 240, 240) if k % 2 == 0 else (40, 40, 40), depth),
                     [(a[0], a[1] - ra), (b[0], b[1] - rb), (b[0], b[1] + rb), (a[0], a[1] + ra)])

    def _light_buffer(self):
        ls = getattr(self, "light_surf", None)
        if ls is None or ls.get_width() < max(W, FULL_W) or ls.get_height() < max(H, FULL_H):
            self.light_surf = pygame.Surface((max(W, FULL_W), max(H, FULL_H)))
            self.light_surf.fill((0, 0, 0))

    def photo_weather(self, k):
        """Rain or snow for a hi-res still: a fresh scatter over the whole frame."""
        th = self.th
        if not (th.get("rain") or th.get("precip_snow", th["snow"]) > 0.3):
            return
        rnd = random.Random(4)
        s = self.screen
        for _ in range(int(160 * k * k)):
            x, y = rnd.uniform(0, W), rnd.uniform(0, H)
            sz = rnd.uniform(1, 3)
            if th.get("rain"):
                ln = (10 + 9 * sz) * k
                c = 150 + int(sz * 25)
                pygame.draw.line(s, (c, c, c), (x, y), (x - 2 * k, y - ln), max(1, int(k / 2)))
            else:
                pygame.draw.circle(s, WHITE if sz > 1.8 else (120, 120, 120), (x, y), sz * k * 0.8)

    def free_scaled(self):
        """Drop the big panoramas a hi-res photo needed."""
        for key in [key for key in self.pano_scaled if (key[0] == "grad" and key[2] > FULL_W)
                    or (key[0] != "grad" and key[1] > 1.4)]:
            del self.pano_scaled[key]
        self.vignettes = {k: v for k, v in self.vignettes.items() if k[1] <= FULL_W}

    def draw_beams(self):
        """Lighthouse beams: added onto the frame like the headlights."""
        if not self.beams:
            return
        self._light_buffer()
        ls = self.light_surf
        x0 = y0 = 1e9
        x1 = y1 = -1e9
        for pts, v in self.beams:
            fillpoly(ls, (v, v, v), pts)
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            x0, x1, y0, y1 = min(x0, min(xs)), max(x1, max(xs)), min(y0, min(ys)), max(y1, max(ys))
        self.beams = []
        rect = pygame.Rect(int(x0) - 4, int(y0) - 4, int(x1 - x0) + 8, int(y1 - y0) + 8).clip(
            pygame.Rect(0, 0, W, H))
        if rect.w > 2 and rect.h > 2:
            self.screen.blit(ls, rect.topleft, rect, special_flags=pygame.BLEND_ADD)
            ls.fill((0, 0, 0), rect)

    # ----------------------------------------------------------- post effects
    def speed_lines(self, cam, ratio):
        if ratio < 0.72 or not self.q["speed_lines"]:
            return
        n = int((ratio - 0.72) * 90)
        cx, cy = W / 2, cam.horizon
        light_bg = self.th["haze"][0] > 120
        for _ in range(n):
            ang = random.uniform(0, 2 * math.pi)
            r0 = random.uniform(0.55, 0.85) * W * 0.6
            ln = random.uniform(40, 160) * ratio
            dx, dy = math.cos(ang), math.sin(ang) * 0.75
            g = random.randint(70, 120) if light_bg else random.randint(90, 170)
            pygame.draw.line(self.screen, (g, g, g), (cx + dx * r0, cy + dy * r0),
                             (cx + dx * (r0 + ln), cy + dy * (r0 + ln)), 1)

    def snowfall(self, dt, cam_turn, speed_ratio, k=1.0):
        """Falling snow (and rain, via rainfall). k: the view is k times 1280x720 (flakes live
        in 1280x720 units and are drawn scaled)."""
        th = self.th
        rain = th.get("precip_rain", 1.0 if th.get("rain") else 0.0)
        snow = th.get("precip_snow", 1.0 if th["snow"] else 0.0)
        if rain > 0.04:
            self.rainfall(dt, cam_turn, speed_ratio, rain, k)
        if snow < 0.04:
            return
        bw, bh = W / k, H / k
        for f in self.flakes[:int(self.q["snow"] * min(1.0, snow))]:
            f[1] += (40 + 60 * f[2]) * dt * (1 + speed_ratio)
            f[0] += (-cam_turn * 900 + math.sin(f[1] * 0.02) * 20) * dt * f[2] * 0.5
            if f[1] > bh:
                f[1] = random.uniform(-20, 0)
                f[0] = random.uniform(0, bw)
            f[0] %= bw
            pygame.draw.circle(self.screen, WHITE if f[2] > 1.8 else (120, 120, 120), (f[0] * k, f[1] * k), f[2] * k)

    def rainfall(self, dt, cam_turn, speed_ratio, amount=1.0, k=1.0):
        """Rain: thin streaks falling fast, leaning with speed and with the camera's turn."""
        s = self.screen
        lean = -cam_turn * 40 - speed_ratio * 6
        bw, bh = W / k, H / k
        width = max(1, round(k * 0.8))
        for f in self.flakes[:int((self.q["snow"] + 40) * min(1.0, amount))]:
            f[1] += (700 + 260 * f[2]) * dt * (1 + speed_ratio * 0.6)
            f[0] += (lean * 25 - cam_turn * 600) * dt
            if f[1] > bh:
                f[1] = random.uniform(-60, 0)
                f[0] = random.uniform(0, bw)
            f[0] %= bw
            ln = 10 + 9 * f[2] + speed_ratio * 10
            c = 150 + int(f[2] * 25)
            pygame.draw.line(s, (c, c, c), (f[0] * k, f[1] * k), ((f[0] + lean * ln * 0.05) * k, (f[1] - ln) * k), width)

    def post(self):
        if self.q["vignette"]:
            for surf, pos in self.vignette():
                self.screen.blit(surf, pos, special_flags=pygame.BLEND_MULT)
