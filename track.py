"""Circuits: hand-made layouts plus a seeded random generator.

Each track is a closed Catmull-Rom spline resampled into evenly spaced segments.
Control point 0 is the start/finish line, so it should sit on a straight.
"""
import math
import random

from config import SEG_LEN, wrap_angle


def _stadium(length, radius, n_arc=8):
    """Oval: two straights joined by semicircles; starts mid-straight.

    Straights get points at the same spacing as the arcs so the spline stays even.
    """
    half = length / 2
    step = math.pi * radius / n_arc
    n_str = max(1, round(length / step))
    xs = [-half + length * k / n_str for k in range(1, n_str)]
    pts = [(x, 0) for x in xs if x >= 0]
    for k in range(n_arc + 1):
        a = -math.pi / 2 + math.pi * k / n_arc
        pts.append((half + radius * math.cos(a), radius + radius * math.sin(a)))
    pts += [(x, 2 * radius) for x in reversed(xs)]
    for k in range(n_arc + 1):
        a = math.pi / 2 + math.pi * k / n_arc
        pts.append((-half + radius * math.cos(a), radius + radius * math.sin(a)))
    pts += [(x, 0) for x in xs if x < 0]
    return pts


def _rounded(corners, step=34.0):
    """A closed path from polygon corners [(x, z, radius)]: straight edges joined by circular
    fillets of the given radius (street-circuit corners, chicanes). The lap starts halfway
    along the first edge."""
    n = len(corners)
    arcs = []
    for i in range(n):
        x0, z0, _ = corners[i - 1]
        x1, z1, r = corners[i]
        x2, z2, _ = corners[(i + 1) % n]
        ux, uz = x1 - x0, z1 - z0
        vx, vz = x2 - x1, z2 - z1
        lu, lv = math.hypot(ux, uz), math.hypot(vx, vz)
        ux, uz, vx, vz = ux / lu, uz / lu, vx / lv, vz / lv
        turn = math.atan2(ux * vz - uz * vx, ux * vx + uz * vz)       # + = left
        d = r * math.tan(abs(turn) / 2)
        p_in = (x1 - ux * d, z1 - uz * d)
        side = 1 if turn > 0 else -1
        cx, cz = p_in[0] - uz * r * side, p_in[1] + ux * r * side       # centre on the inside
        a0 = math.atan2(p_in[1] - cz, p_in[0] - cx)
        k = max(1, int(abs(turn) * r / step + 0.5))
        arcs.append([(cx + r * math.cos(a0 + turn * j / k), cz + r * math.sin(a0 + turn * j / k))
                     for j in range(k + 1)])
    pts = []
    for i in range(n):
        a_end = arcs[i][-1]
        b_start = arcs[(i + 1) % n][0]
        seg = math.dist(a_end, b_start)
        m = max(1, int(seg / step))
        pts += arcs[i]
        pts += [(a_end[0] + (b_start[0] - a_end[0]) * j / m, a_end[1] + (b_start[1] - a_end[1]) * j / m)
                for j in range(1, m)]
    # start halfway along the edge between corner 0 and corner 1
    a_end, b_start = arcs[0][-1], arcs[1 % n][0]
    first = len(arcs[0])
    m = max(1, int(math.dist(a_end, b_start) / step))
    mid = first + (m - 1) // 2
    return pts[mid:] + pts[:mid]


def _figure8(a=330, b=210, n=24):
    # lemniscate of Gerono, starting on the straight-ish crossing section
    pts = []
    for k in range(n):
        t = 2 * math.pi * k / n + math.pi / 2 + 0.35
        pts.append((a * math.cos(t), b * math.sin(2 * t)))
    return pts


# name: (control points, scale, road width)
CIRCUITS = {
    "CLASSIC": ([
        (0, 0), (150, 0), (250, 30), (290, 110), (250, 180), (170, 170),
        (130, 110), (70, 120), (40, 200), (80, 280), (200, 300), (320, 290),
        (400, 230), (420, 120), (380, 20), (400, -80), (320, -150), (180, -140),
        (60, -120), (-40, -60),
    ], 1.3, 16.0),
    "SPEEDWAY": (_stadium(620, 150), 1.0, 22.0),
    "HAIRPINS": ([
        (0, 0), (160, 0), (250, 20), (270, 90), (200, 120), (120, 110),
        (60, 150), (80, 220), (190, 230), (300, 220), (380, 270), (360, 350),
        (250, 380), (120, 380), (10, 350), (-70, 290), (-80, 200), (-150, 150),
        (-210, 80), (-180, 10), (-100, -10),
    ], 1.25, 13.0),
    "FIGURE 8": (_figure8(), 1.0, 16.0),
    "GRAND PRIX": ([
        (0, 0), (300, 0), (420, 40), (460, 140), (400, 220), (300, 220),
        (250, 290), (300, 370), (420, 380), (520, 330), (610, 380), (620, 480),
        (520, 560), (320, 560), (160, 520), (40, 570), (-100, 530), (-160, 410),
        (-80, 300), (-150, 200), (-210, 100), (-150, 10),
    ], 1.2, 16.0),
    "COASTLINE": ([         # fast and flowing
        (0, 0), (220, 0), (400, -20), (540, 30), (600, 140), (560, 260), (450, 320), (380, 420),
        (420, 540), (540, 600), (640, 680), (600, 800), (460, 840), (300, 800), (180, 700),
        (60, 640), (-80, 660), (-200, 600), (-240, 480), (-180, 360), (-220, 240), (-200, 100),
        (-120, 20),
    ], 1.0, 18.0),
    "CITY LOOP": (_rounded([   # street circuit: square corners between the walls
        (-200, 0, 36), (400, 0, 36), (400, 240, 36), (600, 240, 36), (600, 500, 36), (360, 500, 36),
        (360, 660, 36), (60, 660, 36), (60, 440, 36), (-200, 440, 36),
    ]), 1.0, 14.0),
    "TWISTER": ([           # tight and technical
        (0, 0), (140, 0), (210, 40), (200, 110), (130, 130), (90, 190), (130, 250), (220, 260),
        (280, 320), (250, 400), (160, 420), (60, 380), (-20, 420), (-110, 400), (-150, 320),
        (-90, 250), (-150, 180), (-200, 100), (-150, 30), (-80, 0),
    ], 1.55, 13.0),
    "RING": (_rounded([       # a road course inside an oval, with a chicane
        (-100, 0, 120), (170, 0, 50), (230, 150, 55), (420, 150, 55), (480, 0, 50),
        (660, 0, 150), (790, 300, 170), (580, 470, 150), (250, 470, 40),
        (205, 420, 40), (150, 420, 40), (105, 470, 40), (-150, 470, 140), (-260, 230, 140),
    ]), 1.0, 17.0),
}
TRACK_NAMES = list(CIRCUITS) + ["RANDOM"]


def catmull(p0, p1, p2, p3, t):
    t2, t3 = t * t, t * t * t
    return tuple(
        0.5 * (2 * b + (-a + c) * t + (2 * a - 5 * b + 4 * c - d) * t2
               + (-a + 3 * b - 3 * c + d) * t3)
        for a, b, c, d in zip(p0, p1, p2, p3)
    )


class Track:
    def __init__(self, control, width, name, crossing_ok=False):
        self.name = name
        self.width = width
        self.wall = width / 2 + 12.0
        self.wall_l = self.wall_r = self.wall      # soft walls each side (the city sits closer)
        self.crossing_ok = crossing_ok
        pts = control
        n = len(pts)
        dense = []
        for i in range(n):
            p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            for k in range(60):
                dense.append(catmull(p0, p1, p2, p3, k / 60))

        # resample at uniform spacing
        center = [dense[0]]
        acc = 0.0
        for i in range(1, len(dense) + 1):
            a, b = dense[i - 1], dense[i % len(dense)]
            seg = math.dist(a, b)
            while acc + seg >= SEG_LEN:
                t = (SEG_LEN - acc) / seg
                a = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                center.append(a)
                seg = math.dist(a, b)
                acc = 0.0
            acc += seg
        if math.dist(center[-1], center[0]) < SEG_LEN * 0.5:
            center.pop()
        self.center = center
        self.n = n = len(center)

        self.tangent, self.right, self.heading = [], [], []
        for i in range(n):
            a, b = center[i - 1], center[(i + 1) % n]
            dx, dz = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(dx, dz)
            tx, tz = dx / ln, dz / ln
            self.tangent.append((tx, tz))
            self.right.append((tz, -tx))
            self.heading.append(math.atan2(tz, tx))

        # cross-section points used by the renderer: L, Lcurb, dashL, dashR, Rcurb, R
        hw = width / 2
        self.ground_pts = []
        for i in range(n):
            c, (rx, rz) = center[i], self.right[i]
            self.ground_pts.append([(c[0] + rx * o, c[1] + rz * o) for o in
                                    (-hw, -hw + 0.9, -0.18, 0.18, hw - 0.9, hw)])
        self.left_edge = [g[0] for g in self.ground_pts]
        self.right_edge = [g[5] for g in self.ground_pts]
        self.turn = [wrap_angle(self.heading[(i + 1) % n] - self.heading[i]) for i in range(n)]
        self.curv = [abs(t) for t in self.turn]       # + turn = left-hander

    def nearest(self, x, z, hint=None):
        if hint is None:
            rng = range(self.n)
        else:
            rng = (i % self.n for i in range(hint - 40, hint + 41))
        best, bi = 1e18, 0
        for i in rng:
            c = self.center[i]
            d = (c[0] - x) ** 2 + (c[1] - z) ** 2
            if d < best:
                best, bi = d, i
        c, r = self.center[bi], self.right[bi]
        lat = (x - c[0]) * r[0] + (z - c[1]) * r[1]
        return bi, lat

    def curvature_ahead(self, idx, count):
        return sum(self.curv[(idx + k) % self.n] for k in range(count))

    def turn_ahead(self, idx, count):
        """Signed heading change over the next `count` samples (+ = turning left)."""
        return sum(self.turn[(idx + k) % self.n] for k in range(count))

    def problems(self):
        """Return a list of layout problems (empty = drivable)."""
        out = []
        if max(self.curv) > 0.16:          # tighter than ~25 unit radius
            out.append(f"too tight ({max(self.curv):.2f})")
        if not self.crossing_ok:
            gap = self.width + 24
            step = 3
            pts = self.center
            for i in range(0, self.n, step):
                xi, zi = pts[i]
                for j in range(i + 12, self.n, step):
                    if self.n - (j - i) < 12:
                        continue
                    if abs(pts[j][0] - xi) < gap and abs(pts[j][1] - zi) < gap \
                            and math.dist(pts[i], pts[j]) < gap:
                        out.append(f"too close at {i}/{j}")
                        return out
        return out


def build_circuit(name):
    from envs import TRACK_WALLS
    pts, scale, width = CIRCUITS[name]
    t = Track([(x * scale, z * scale) for x, z in pts], width, name, crossing_ok=(name == "FIGURE 8"))
    if name in TRACK_WALLS:
        left, right = TRACK_WALLS[name]
        t.wall_l, t.wall_r = width / 2 + left, width / 2 + right
    return t


def random_track(seed):
    """Deterministic random closed circuit. Retries until the layout is drivable."""
    rnd = random.Random(seed)
    for _ in range(400):
        # star-shaped polar curve r(angle) = smooth sum of harmonics -> never self-intersects
        n = rnd.randint(12, 18)
        base = rnd.uniform(230, 340)
        harmonics = [(h, rnd.uniform(0.08, 0.34) / (h ** 0.3), rnd.uniform(0, 2 * math.pi))
                     for h in range(2, 6)]
        stretch = rnd.uniform(1.0, 1.5)
        pts = []
        for k in range(n):
            a = 2 * math.pi * (k + rnd.uniform(-0.25, 0.25)) / n
            r = base * (1 + sum(amp * math.sin(h * a + ph) for h, amp, ph in harmonics))
            r *= rnd.uniform(0.78, 1.15)             # local kinks for corners
            if r < base * 0.3:
                break
            pts.append((math.cos(a) * r * stretch, math.sin(a) * r))
        if len(pts) < n:
            continue
        # start the lap halfway along the longest gap (likely a straight)
        k = max(range(n), key=lambda i: math.dist(pts[i], pts[(i + 1) % n]))
        a, b = pts[k], pts[(k + 1) % n]
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        pts = [mid] + pts[k + 1:] + pts[:k + 1]
        # reverse direction half the time for variety
        if rnd.random() < 0.5:
            pts = [pts[0]] + pts[1:][::-1]
        width = rnd.choice((14.0, 16.0, 18.0))
        t = Track(pts, width, f"RANDOM #{seed}")
        if t.n < 260 or t.n > 1100:
            continue
        if not t.problems():
            return t
    return build_circuit("CLASSIC")


def make_track(name, seed=0):
    return random_track(seed) if name == "RANDOM" else build_circuit(name)
