"""Where each circuit is set (a city, a beach, an oval, an airfield...) and what's built there.

build(sc, rnd) fills the scenery for the track's setting. Everything is world space on flat
ground (y = 0) and placed deterministically from the track name, so it never shuffles.

  sc.plants : billboards: trees, palms, umbrellas, hay bales...   (x, z, var, scale, kind)
  sc.boxes  : buildings and structures                              Box
  sc.props  : 3D props drawn one by one                             (kind, x, z, data)
  sc.walls  : concrete wall blocks along the track                  (p0, p1, height, colour, fence)
  sc.decals : flat shapes on the ground                             (points, colour key)
  sc.sea    : the shoreline (water on its -z side) or None
  sc.stands : grandstands, each a list of (front, back) point pairs
"""
import math

import numpy as np

# which setting each hand-made circuit gets (random tracks pick from RANDOM_ENVS by seed)
TRACK_ENV = {
    "CLASSIC": "COUNTRY", "SPEEDWAY": "OVAL", "HAIRPINS": "CLIFFS", "FIGURE 8": "AIRFIELD",
    "GRAND PRIX": "PADDOCK", "COASTLINE": "BEACH", "CITY LOOP": "CITY", "TWISTER": "FOREST",
    "RING": "STADIUM",
}
RANDOM_ENVS = ("COUNTRY", "FOREST", "GENERIC", "CLIFFS")
ENV_NAMES = {"COUNTRY": "FARMLAND", "OVAL": "SUPERSPEEDWAY", "CLIFFS": "MOUNTAIN PASS",
             "AIRFIELD": "AIRFIELD", "PADDOCK": "GRAND PRIX PARK", "BEACH": "SEAFRONT",
             "CITY": "DOWNTOWN", "FOREST": "PINE FOREST", "STADIUM": "MOTOR STADIUM",
             "GENERIC": "OPEN COUNTRY"}

#   backdrop : the sky panorama's horizon (mountains / hills / alps / skyline / coast)
#   flora    : (kind, weight) billboards scattered round the track; density scales how many
#   barriers : tyre walls ("tyres") or steel guard rails ("rail") on the outside of corners
#   posts    : white delineator posts along the verges
STYLE = {
    "GENERIC": dict(backdrop="mountains", flora=None, density=1.0, barriers="tyres", posts=True),
    "COUNTRY": dict(backdrop="hills", flora=[("round", 6), ("pine", 2), ("bush", 3)], density=0.8,
                    barriers="tyres", posts=True),
    "FOREST": dict(backdrop="alps", flora=[("pine", 12), ("rock", 1)], density=2.3, barriers="rail",
                   posts=True),
    "CLIFFS": dict(backdrop="alps", flora=[("pine", 5), ("rock", 3)], density=0.8, barriers="rail",
                   posts=True),
    "BEACH": dict(backdrop="coast", flora=[("palm", 8), ("bush", 2)], density=0.75, barriers="tyres",
                  posts=True),
    "CITY": dict(backdrop="skyline", flora=[("round", 1)], density=0.0, barriers=None, posts=False,
                 city=True, main_stand=False),
    "OVAL": dict(backdrop="hills", flora=[("round", 3), ("pine", 1)], density=0.3, barriers=None,
                 posts=False, main_stand=False),
    "STADIUM": dict(backdrop="hills", flora=[("round", 2), ("pine", 2), ("bush", 1)], density=0.5,
                    barriers="tyres", posts=True),
    "PADDOCK": dict(backdrop="mountains", flora=[("round", 3), ("pine", 3), ("bush", 1)], density=0.7,
                    barriers="tyres", posts=True),
    "AIRFIELD": dict(backdrop="hills", flora=[("bush", 3), ("round", 1)], density=0.3, barriers="tyres",
                     posts=True),
    "HIGHWAY": dict(backdrop="hills", flora=None, density=0.0, barriers="rail", posts=True),
}

# walls the cars actually hit: (extra beyond the road edge on the left, on the right).
# The city is lined with concrete; the oval has an outer wall (its right side is the outside).
TRACK_WALLS = {"CITY LOOP": (1.2, 1.2), "SPEEDWAY": (12.0, 3.0)}
CAR_HALF = 1.05            # a car's half width: the visual wall face sits this far past the limit

AD_WORDS = ("GREYLINE", "APEX", "NOIR", "MONO", "SECTOR 3", "TARMAC", "LATE BRAKE", "FULL THROTTLE")


def env_for(track_name, seed=0):
    if track_name in TRACK_ENV:
        return TRACK_ENV[track_name]
    if track_name.startswith("RANDOM"):
        return RANDOM_ENVS[seed % len(RANDOM_ENVS)]
    return "GENERIC"


class Box:
    """A building or structure: a box (optionally with a pitched roof) on the ground.

    u = (ux, uz) is its length axis (half length hu), v its width axis (half width hv).
    style: "office" (glass floors), "flat" (rows of windows), "plain", "hangar", "pit",
    "barn", "glass" (control-tower cab), "deck" (bridges, piers: a slab in the air)."""
    __slots__ = ("cx", "cz", "ux", "uz", "hu", "hv", "y0", "y1", "shade", "style", "roof", "label",
                 "seed", "antenna", "label_face", "poly", "faces")

    def __init__(self, cx, cz, ux, uz, hu, hv, y1, y0=0.0, shade=1.0, style="plain", roof=0.0,
                 label=None, seed=0, antenna=False, label_face="v-", poly=None):
        self.cx, self.cz, self.ux, self.uz = cx, cz, ux, uz
        self.hu, self.hv, self.y0, self.y1 = hu, hv, y0, y1
        self.shade, self.style, self.roof = shade, style, roof
        self.label, self.seed, self.antenna, self.label_face = label, seed, antenna, label_face
        self.poly = poly          # rock outcrops: [(x, z, top height)] round the footprint
        self.faces = None         # the renderer's world-space faces, built once


def rock(cx, cz, r, h, rnd):
    """A rock outcrop: an irregular prism rising to an off-centre peak (drawn like a building)."""
    n = rnd.randint(8, 10)
    pts = []
    for k in range(n):
        a = 2 * math.pi * k / n + rnd.uniform(-0.15, 0.15)
        rr = r * rnd.uniform(0.78, 1.12)
        pts.append((cx + math.cos(a) * rr, cz + math.sin(a) * rr, h * rnd.uniform(0.3, 0.75)))
    return Box(cx, cz, 1.0, 0.0, r * 1.1, r * 1.1, h, style="rock", poly=pts, shade=rnd.uniform(0.85, 1.15),
               seed=rnd.randrange(1 << 20))


# ---------------------------------------------------------------- placement helper
class Placer:
    CELL = 16.0              # track sample lookup
    OCC = 4.0                # occupancy grid for things already placed

    def __init__(self, sc, rnd):
        t = sc.track
        self.sc, self.t, self.rnd = sc, t, rnd
        self.hw = t.width / 2
        self.grid = {}
        c = self.CELL
        for i, (x, z) in enumerate(t.center):
            self.grid.setdefault((int(x // c), int(z // c)), []).append(i)
        self.occ = set()
        xs = [p[0] for p in t.center]
        zs = [p[1] for p in t.center]
        self.bbox = (min(xs), min(zs), max(xs), max(zs))
        self._field = None
        cen = np.array(t.center, dtype=float)
        self._poly = (cen[:, 0], cen[:, 1], np.roll(cen[:, 0], 1), np.roll(cen[:, 1], 1))

    def pt(self, i, off):
        """World point at track sample i, `off` to the right of the centre line."""
        t = self.t
        (x, z), (rx, rz) = t.center[i % t.n], t.right[i % t.n]
        return x + rx * off, z + rz * off

    def samples_in(self, x0, z0, x1, z1):
        c = self.CELL
        out = []
        for gx in range(int(x0 // c), int(x1 // c) + 1):
            for gz in range(int(z0 // c), int(z1 // c) + 1):
                out.extend(self.grid.get((gx, gz), ()))
        return out

    def track_dist(self, x, z, reach=60.0):
        """Distance to the centre line (capped at reach)."""
        best = reach * reach
        cen = self.t.center
        for i in self.samples_in(x - reach, z - reach, x + reach, z + reach):
            cx, cz = cen[i]
            d = (cx - x) ** 2 + (cz - z) ** 2
            if d < best:
                best = d
        return math.sqrt(best)

    def far_dist(self, x, z):
        """Rough distance to the centre line (a 20-unit grid, built once): for placing things
        far out, where a few units don't matter."""
        if self._field is None:
            x0, z0, x1, z1 = self.bbox
            pad, c = 760.0, 20.0
            gx = np.arange(x0 - pad, x1 + pad, c, dtype=np.float32)
            gz = np.arange(z0 - pad, z1 + pad, c, dtype=np.float32)
            px, pz = np.meshgrid(gx, gz, indexing="ij")
            px, pz = px.ravel(), pz.ravel()
            cen = np.array(self.t.center[::3], dtype=np.float32)     # every 12 units is plenty here
            best = np.full(len(px), np.inf, dtype=np.float32)
            for k in range(0, len(cen), 48):
                ch = cen[k:k + 48]
                dx = px[:, None] - ch[None, :, 0]
                dz = pz[:, None] - ch[None, :, 1]
                best = np.minimum(best, (dx * dx + dz * dz).min(axis=1))
            self._field = (x0 - pad, z0 - pad, c, np.sqrt(best).reshape(len(gx), len(gz)))
        ox, oz, c, f = self._field
        i, j = int((x - ox) / c + 0.5), int((z - oz) / c + 0.5)
        if 0 <= i < f.shape[0] and 0 <= j < f.shape[1]:
            return float(f[i, j])
        return 1e9

    def rect_clear(self, cx, cz, ux, uz, hu, hv, margin):
        """Is the whole rectangle at least road edge + margin away from the track?"""
        lim = self.hw + margin
        vx, vz = -uz, ux
        ex = abs(ux) * hu + abs(vx) * hv + lim
        ez = abs(uz) * hu + abs(vz) * hv + lim
        cen = self.t.center
        for i in self.samples_in(cx - ex, cz - ez, cx + ex, cz + ez):
            px, pz = cen[i]
            dx, dz = px - cx, pz - cz
            du = abs(dx * ux + dz * uz) - hu
            dv = abs(dx * vx + dz * vz) - hv
            if du < lim and dv < lim and math.hypot(max(du, 0.0), max(dv, 0.0)) < lim:
                return False
        return True

    def cells(self, cx, cz, ux, uz, hu, hv, pad=0.0):
        vx, vz = -uz, ux
        ex = abs(ux) * hu + abs(vx) * hv + pad
        ez = abs(uz) * hu + abs(vz) * hv + pad
        c = self.OCC
        return [(gx, gz) for gx in range(int((cx - ex) // c), int((cx + ex) // c) + 1)
                for gz in range(int((cz - ez) // c), int((cz + ez) // c) + 1)]

    def free(self, cells):
        occ = self.occ
        return not any(c in occ for c in cells)

    def add_box(self, box, margin=6.0, pad=1.5, check=True):
        cl = self.cells(box.cx, box.cz, box.ux, box.uz, box.hu, box.hv, pad)
        if check and not (self.free(cl) and self.rect_clear(box.cx, box.cz, box.ux, box.uz, box.hu, box.hv,
                                                             margin)):
            return False
        self.occ.update(cl)
        self.sc.boxes.append(box)
        return True

    def claim(self, x, z, r):
        self.occ.update(self.cells(x, z, 1.0, 0.0, r, r))

    def spot_free(self, x, z, r, margin):
        return self.free(self.cells(x, z, 1.0, 0.0, r, r)) and self.track_dist(x, z, self.hw + margin + 2) \
            >= self.hw + margin

    def add_plant(self, x, z, kind, scale=1.0, margin=8.0):
        if not self.free([(int(x // self.OCC), int(z // self.OCC))]):
            return False
        if self.track_dist(x, z, self.hw + margin + 2) < self.hw + margin:
            return False
        self.sc.plants.append((x, z, self.rnd.random(), scale, kind))
        return True

    def pick(self, weights):
        total = sum(w for _, w in weights)
        r = self.rnd.random() * total
        for kind, w in weights:
            r -= w
            if r <= 0:
                return kind
        return weights[-1][0]

    def inside_loop(self, x, z):
        """Point-in-polygon against the centre line (is it in the infield?)."""
        xi, zi, xj, zj = self._poly
        cross = (zi > z) != (zj > z)
        xint = (xj - xi) * (z - zi) / np.where(zj - zi == 0, 1e-12, zj - zi) + xi
        return bool(np.count_nonzero(cross & (x < xint)) % 2)

    # ------------------------------------------------------------ shared builders
    def scatter_flora(self, weights, density, near=9.0, far=70.0, step=(3, 7), chance=0.55, scale=(0.75, 1.45)):
        if not density or not weights:
            return
        rnd, t = self.rnd, self.t
        i = 0
        while i < t.n:
            for side in (-1, 1):
                if rnd.random() < min(0.95, chance * density):
                    off = side * (self.hw + rnd.uniform(near, far))
                    x, z = self.pt(i, off)
                    self.add_plant(x + rnd.uniform(-6, 6), z + rnd.uniform(-6, 6), self.pick(weights),
                                   rnd.uniform(*scale), margin=near - 1)
            i += max(1, int(rnd.randint(*step) / max(1.0, density ** 0.5)))

    def walls(self, offsets, fence=False, height=1.15, every=3):
        """Concrete walls along the track at lateral offsets (one per side)."""
        n = self.t.n
        for side, off in offsets:
            for k, i in enumerate(range(0, n, every)):
                p0 = self.pt(i, side * off)
                p1 = self.pt(i + every, side * off)
                ad = (k // 3) % 9 == 4                     # now and then a white sponsor panel
                self.sc.walls.append((p0, p1, height, 1 if ad else 0, fence))

    def stand(self, i0, i1, side, front, back, step=4, check=True, roof=True, top=7.0):
        """A grandstand from sample i0 to i1 on one side; returns True if it fits."""
        pts = []
        for i in range(i0, i1 + 1, step):
            f = self.pt(i, side * (self.hw + front))
            b = self.pt(i, side * (self.hw + back))
            if check and (self.track_dist(*f, self.hw + front) < self.hw + front - 1.5
                          or not self.free(self.cells(f[0], f[1], 1, 0, 2, 2))
                          or not self.free(self.cells(b[0], b[1], 1, 0, 2, 2))):
                return False
            pts.append((f, b))
        if len(pts) < 2:
            return False
        rnd = self.rnd
        crowd = []
        for k in range(len(pts) - 1):
            (f0, b0), (f1, b1) = pts[k], pts[k + 1]
            seg = []
            for _ in range(int(math.dist(f0, f1) * 2.6)):
                u, v = rnd.random(), rnd.uniform(0.1, 0.9)
                fx, fz = f0[0] + (f1[0] - f0[0]) * u, f0[1] + (f1[1] - f0[1]) * u
                bx, bz = b0[0] + (b1[0] - b0[0]) * u, b0[1] + (b1[1] - b0[1]) * u
                seg.append((fx + (bx - fx) * v, 1.5 + (top - 1.5) * v + 0.35, fz + (bz - fz) * v, rnd.random()))
            crowd.append(seg)
            for (x, z) in (f0, b0, ((f0[0] + b1[0]) / 2, (f0[1] + b1[1]) / 2)):
                self.claim(x, z, 3.0)
        self.sc.stands.append((pts, crowd, {"roof": roof, "top": top}))
        return True

    def straights(self, min_len=40, curv=0.012):
        """[(start, end)] runs of samples that are (nearly) straight."""
        t = self.t
        out, start = [], None
        for i in range(t.n + 1):
            straight = i < t.n and abs(t.turn_ahead(i - 3, 7)) < curv * 7
            if straight and start is None:
                start = i
            elif not straight and start is not None:
                if i - start >= min_len:
                    out.append((start, i - 1))
                start = None
        return out

    def corners(self):
        """[(mid sample, sign)] for each corner (sign +1 = left-hander)."""
        c = self.sc.corner
        out = []
        i = 0
        n = len(c)
        while i < n:
            if c[i]:
                j = i
                while j < n and c[j] == c[i]:
                    j += 1
                out.append(((i + j) // 2, c[i]))
                i = j
            else:
                i += 1
        return out

    def lights_ring(self, every=60, off=26.0, height=24.0):
        """Floodlight masts round the track, facing it."""
        t = self.t
        for k, i in enumerate(range(0, t.n, every)):
            for side in ((1, -1) if k % 2 else (-1, 1)):
                x, z = self.pt(i, side * (self.hw + off))
                if self.spot_free(x, z, 2.0, off - 3):
                    rx, rz = t.right[i]
                    face = math.atan2(-rz * side, -rx * side)      # towards the track
                    self.sc.props.append(("flood", x, z, (height, face)))
                    self.claim(x, z, 2.5)
                    break


# ---------------------------------------------------------------- settings
def build(sc, rnd, seed=0):
    p = Placer(sc, rnd)
    env = sc.env
    style = STYLE[env]
    fn = BUILDERS.get(env)
    if fn:
        fn(p, rnd)
    if style["flora"]:
        p.scatter_flora(style["flora"], style["density"])


def _city(p, rnd):
    sc, t = p.sc, p.t
    hw = p.hw
    wl, wr = TRACK_WALLS["CITY LOOP"]
    edge = wr + CAR_HALF                    # the wall face, beyond the road edge
    face = hw + edge
    p.walls([(-1, hw + wl + CAR_HALF + 0.25), (1, face + 0.25)])
    p.stand(-20, 14, -1, edge + 3.0, edge + 15.0, step=2, check=False)   # grandstand on the start straight
    # a footbridge over the main straight, with the game's name on it
    i = 58
    (cx, cz), (tx, tz) = t.center[i], t.tangent[i]
    rx, rz = t.right[i]
    sc.boxes.append(Box(cx, cz, rx, rz, face + 5, 1.7, 7.6, y0=6.2, style="deck", shade=1.15,
                        label="GREYLINE", label_face="v-"))
    for s in (-1, 1):
        px, pz = cx + rx * s * (face + 3.5), cz + rz * s * (face + 3.5)
        sc.boxes.append(Box(px, pz, rx, rz, 0.7, 0.7, 6.2, shade=0.9))
        p.claim(px, pz, 3.0)
    # street lamps behind the walls, arms out over the road
    lamps = []
    side = 1
    for i in range(4, t.n, 11):
        x, z = p.pt(i, side * (face + 1.4))
        lamps.append((x, z, i, side))
        side = -side
    sc.lamps = lamps
    sc.lamp_style = "street"
    # the street frontage: blocks facing the road, then the city behind them
    for side in (-1, 1):
        i = 0
        while i < t.n:
            w = rnd.uniform(9, 16)
            d = rnd.uniform(9, 15)
            x, z = p.pt(i, side * (face + 4.0 + d))
            tx, tz = t.tangent[i]
            h = rnd.uniform(14, 34)
            box = Box(x, z, tx, tz, w, d, h, shade=rnd.uniform(0.75, 1.25),
                      style=rnd.choice(("office", "flat", "flat")), seed=rnd.randrange(1 << 30))
            p.add_box(box, margin=wr + CAR_HALF + 3.0, pad=0.8)
            i += max(2, int((2 * w + rnd.uniform(1, 5)) / 4))
    x0, z0, x1, z1 = p.bbox
    g = 38.0
    gx = x0 - 170
    while gx < x1 + 170:
        gz = z0 - 170
        while gz < z1 + 170:
            x, z = gx + rnd.uniform(-4, 4), gz + rnd.uniform(-4, 4)
            if p.far_dist(x, z) < 150:
                downtown = p.inside_loop(x, z)
                if rnd.random() < 0.1 and not downtown:
                    for _ in range(4):                     # a little park
                        p.add_plant(x + rnd.uniform(-12, 12), z + rnd.uniform(-12, 12), "round",
                                    rnd.uniform(0.6, 0.9), margin=10)
                else:
                    tall = downtown or rnd.random() < 0.15
                    h = rnd.uniform(34, 82) if tall else rnd.uniform(12, 30)
                    hu, hv = rnd.uniform(11, 16), rnd.uniform(11, 16)
                    box = Box(x, z, 1.0, 0.0, hu, hv, h, shade=rnd.uniform(0.7, 1.3),
                              style="office" if tall or rnd.random() < 0.4 else "flat",
                              seed=rnd.randrange(1 << 30), antenna=tall and h > 62)
                    p.add_box(box, margin=wr + CAR_HALF + 3.0, pad=2.0)
            gz += g
        gx += g


def _beach(p, rnd):
    sc, t = p.sc, p.t
    x0, z0, x1, z1 = p.bbox
    base = z0 - p.hw - 46

    def shore(x):
        return base - 16 * (1 + math.sin(x / 170.0)) - 7 * math.sin(x / 61.0 + 1.3)

    xs = [x0 - 2600 + k * 25.0 for k in range(int((x1 - x0 + 5200) / 25) + 1)]
    line = [(x, shore(x)) for x in xs]
    sc.sea = line
    sand = line + [(x, shore(x) + 44 + 6 * math.sin(x / 45.0)) for x in reversed(xs)]
    sc.decals.append((sand, "sand"))
    sc.decals.append((line + [(x, shore(x) + 5) for x in reversed(xs)], "wet"))
    # beach life: umbrellas in clusters, lifeguard towers, palms along the back
    x = x0 - 500
    while x < x1 + 500:
        if rnd.random() < 0.55:
            for _ in range(rnd.randint(2, 5)):
                ux = x + rnd.uniform(-14, 14)
                uz = shore(ux) + rnd.uniform(10, 30)
                p.add_plant(ux, uz, "umbrella", rnd.uniform(0.9, 1.1), margin=5)
        x += rnd.uniform(26, 50)
    x = x0 - 400
    while x < x1 + 400:
        p.add_plant(x, shore(x) + 18, "lifeguard", 1.0, margin=5)
        x += rnd.uniform(150, 210)
    x = x0 - 600
    while x < x1 + 600:
        p.add_plant(x + rnd.uniform(-5, 5), shore(x) + rnd.uniform(40, 58), "palm", rnd.uniform(0.9, 1.35),
                    margin=6)
        x += rnd.uniform(9, 22)
    # beach huts in a row
    x = x0 + 60
    for k in range(9):
        hx = x + k * 15
        hz = shore(hx) + 36
        p.add_box(Box(hx, hz, 1, 0, 5, 3.6, 3.2, shade=1.3, style="plain", roof=1.6, seed=k), margin=6)
    # the pier and the lighthouse out on the point
    px = (x0 + x1) / 2 + 40
    pz = shore(px)
    sc.boxes.append(Box(px, pz - 70, 0, 1, 90, 3.2, 2.4, y0=1.7, style="deck", shade=1.0))
    for k in range(0, 15):
        for s in (-1, 1):
            sc.boxes.append(Box(px + s * 2.6, pz + 14 - k * 12, 1, 0, 0.35, 0.35, 1.7, shade=0.6))
    sc.boxes.append(Box(px, pz - 152, 1, 0, 4.5, 4.0, 5.5, y0=2.4, style="plain", shade=1.2, roof=1.8))
    lx = x1 + 210
    sc.props.append(("lighthouse", lx, shore(lx) - 25, (34.0,)))
    sc.boxes.append(rock(lx - 4, shore(lx) - 22, 9, 4.5, rnd))
    sc.boxes.append(rock(lx + 7, shore(lx) - 31, 7, 3.2, rnd))
    # sailing boats out in the bay
    for k in range(12):
        bx = rnd.uniform(x0 - 900, x1 + 900)
        sc.props.append(("boat", bx, shore(bx) - rnd.uniform(140, 900), (rnd.uniform(0, 6.3), rnd.uniform(0.8, 1.4))))
    # villas inland
    for _ in range(140):
        vx, vz = rnd.uniform(x0 - 150, x1 + 150), rnd.uniform(z0 + 40, z1 + 200)
        if p.far_dist(vx, vz) < 120:
            a = rnd.choice((0.0, math.pi / 2)) + rnd.uniform(-0.2, 0.2)
            box = Box(vx, vz, math.cos(a), math.sin(a), rnd.uniform(5, 9), rnd.uniform(5, 8),
                      rnd.uniform(4, 8), shade=rnd.uniform(1.15, 1.45), style="flat", seed=rnd.randrange(1 << 30))
            if p.add_box(box, margin=16, pad=4):
                for _ in range(2):
                    p.add_plant(vx + rnd.uniform(-14, 14), vz + rnd.uniform(-14, 14), "palm",
                                rnd.uniform(0.8, 1.2), margin=8)
    # the main grandstand sits on the land side, so the sea stays in view
    sc.stand_side = -1


def _oval(p, rnd):
    sc, t = p.sc, p.t
    hw = p.hw
    wl, wr = TRACK_WALLS["SPEEDWAY"]
    edge = wr + CAR_HALF
    face = hw + edge
    p.walls([(1, face + 0.25)], fence=True, height=1.3)
    # grandstands all along the outside of the front stretch and both turns
    n = t.n
    p.stand(-130, 130, 1, edge + 4, edge + 30, step=4, check=False, roof=False, top=13.0)
    mid = n // 2
    p.stand(mid - 60, mid + 60, 1, edge + 4, edge + 20, step=4, check=False, roof=False, top=9.0)
    # floodlight masts behind the stands
    for k, i in enumerate(range(0, n, 45)):
        x, z = p.pt(i, face + 38)
        rx, rz = t.right[i]
        sc.props.append(("flood", x, z, (34.0, math.atan2(-rz, -rx))))
    # infield: apron, pit road and garages along the front straight, the scoring pylon
    apron = [p.pt(i, -hw - 0.2) for i in range(0, n, 2)]
    inner = [p.pt(i, -hw - 9) for i in range(0, n, 2)]
    sc.decals.append((apron + inner[::-1], "apron"))
    pit = [p.pt(i, -hw - 16) for i in range(n - 70, n + 71, 4)]
    pit2 = [p.pt(i, -hw - 26) for i in range(n - 70, n + 71, 4)]
    sc.decals.append((pit + pit2[::-1], "pit"))
    (cx, cz), (tx, tz) = t.center[0], t.tangent[0]
    gx, gz = p.pt(0, -hw - 40)
    p.add_box(Box(gx, gz, tx, tz, 120, 8, 7.5, shade=1.1, style="pit", label="SPEEDWAY", label_face="v-"),
              check=False)
    sc.boxes.append(Box(0.0, 150.0, 1, 0, 2.2, 2.2, 38.0, shade=0.8, style="pylon"))
    sc.boxes.append(Box(-260.0, 150.0, 1, 0, 30, 10, 9, shade=1.0, style="flat", seed=3))
    sc.boxes.append(Box(260.0, 150.0, 1, 0, 30, 10, 9, shade=1.0, style="flat", seed=4))
    for _ in range(60):
        x, z = rnd.uniform(-330, 330), rnd.uniform(60, 240)
        p.add_plant(x, z, "round", rnd.uniform(0.7, 1.1), margin=14)


def _stadium(p, rnd):
    sc, t = p.sc, p.t
    hw = p.hw
    n = t.n
    # pits along the inside of the main straight, stands opposite
    (cx, cz), (tx, tz) = t.center[0], t.tangent[0]
    side = -sc.stand_side if sc.stand_side else -1
    gx, gz = p.pt(0, side * (hw + 22))
    p.add_box(Box(gx, gz, tx, tz, 64, 7, 8.0, shade=1.1, style="pit", label="PIT LANE",
                  label_face="v+" if side > 0 else "v-"), margin=10)
    for s, (a, b) in enumerate(p.straights(30)):
        if a < 15 or b > n - 15:
            continue
        for sd in (1, -1):
            if p.stand(a + 4, min(b - 4, a + 60), sd, 14, 30, step=4):
                break
    for mid, sign in p.corners():
        if rnd.random() < 0.5:
            p.stand(mid - 12, mid + 12, sign, 16, 30, step=4)          # the outside of the corner
    p.lights_ring(every=48, off=34, height=30)
    # the big screen by turn one
    i = 40
    x, z = p.pt(i, -(hw + 30) * side)
    rx, rz = t.right[i]
    if p.spot_free(x, z, 8, 20):
        p.add_box(Box(x, z, t.tangent[i][0], t.tangent[i][1], 9, 0.6, 12, y0=5, style="screen", label="LIVE",
                      label_face="v+" if side < 0 else "v-"), check=False)


def _paddock(p, rnd):
    sc, t = p.sc, p.t
    hw = p.hw
    n = t.n
    (tx, tz) = t.tangent[0]
    side = -1 if (sc.stand_side or 1) > 0 else 1
    gx, gz = p.pt(0, side * (hw + 20))
    p.add_box(Box(gx, gz, tx, tz, 70, 7, 8.5, shade=1.15, style="pit", label="PIT LANE",
                  label_face="v+" if side > 0 else "v-"), margin=10)
    for mid, sign in p.corners():
        if rnd.random() < 0.55:
            p.stand(mid - 14, mid + 14, sign, 18, 32, step=4)           # the outside of the corner
        else:
            x, z = p.pt(mid, sign * (hw + 9))
            if p.spot_free(x, z, 2, 6):                    # marshal post
                p.add_box(Box(x, z, 1, 0, 1.3, 1.3, 2.6, shade=1.3, style="plain"), margin=5, pad=0.5)
    # sponsor boards on the straights
    k = 0
    for a, b in p.straights(40):
        for i in range(a + 6, b - 6, 34):
            sd = 1 if (k % 2) else -1
            x, z = p.pt(i, sd * (hw + 11))
            tx, tz = t.tangent[i]
            p.add_box(Box(x, z, tx, tz, 6.0, 0.25, 4.6, y0=1.6, style="board", label=AD_WORDS[k % len(AD_WORDS)],
                          label_face="v+" if sd > 0 else "v-"), margin=8, pad=0.5)
            k += 1
    # a ferris wheel in the park
    for _ in range(80):
        x, z = rnd.uniform(p.bbox[0], p.bbox[2]), rnd.uniform(p.bbox[1], p.bbox[3])
        if p.spot_free(x, z, 22, 40) and p.inside_loop(x, z):
            sc.props.append(("ferris", x, z, (18.0, rnd.uniform(0, math.pi))))
            p.claim(x, z, 22)
            break
    p.lights_ring(every=90, off=30, height=22)
    # hospitality and paddock buildings behind the pits
    for k in range(6):
        x, z = p.pt(k * 14 - 35, side * (hw + 44))
        p.add_box(Box(x, z, tx, tz, 6, 9, rnd.uniform(5, 9), shade=rnd.uniform(1.0, 1.3), style="flat",
                      seed=k + 7), margin=14)


def _airfield(p, rnd):
    sc, t = p.sc, p.t
    x0, z0, x1, z1 = p.bbox
    rz = z1 + p.hw + 72            # runway centre line, beyond the track
    L, Wd = 760.0, 22.0
    sc.decals.append(([(-L, rz - Wd), (L, rz - Wd), (L, rz + Wd), (-L, rz + Wd)], "runway"))
    for x in range(int(-L) + 60, int(L) - 60, 36):            # centre-line dashes
        sc.decals.append(([(x, rz - 0.5), (x + 18, rz - 0.5), (x + 18, rz + 0.5), (x, rz + 0.5)], "mark"))
    for s in (-1, 1):
        sc.decals.append(([(-L, rz + s * (Wd - 1.6)), (L, rz + s * (Wd - 1.6)), (L, rz + s * (Wd - 0.8)),
                           (-L, rz + s * (Wd - 0.8))], "mark"))
        for k in range(8):                                     # threshold bars at each end
            zz = rz - Wd + 3 + k * 5.2
            xa = s * (L - 8)
            xb = s * (L - 38)
            sc.decals.append(([(min(xa, xb), zz), (max(xa, xb), zz), (max(xa, xb), zz + 2.6), (min(xa, xb), zz + 2.6)],
                              "mark"))
    for x in range(int(-L), int(L) + 1, 40):                  # edge lights (lit at night)
        for s in (-1, 1):
            sc.props.append(("runway_light", float(x), rz + s * (Wd + 1.5), None))
    # taxiway and apron with hangars, the tower and parked planes
    az = z0 - p.hw - 70
    sc.decals.append(([(-300, az - 70), (240, az - 70), (240, az + 18), (-300, az + 18)], "apron"))
    sc.decals.append(([(250, az + 18), (268, az + 18), (268, rz - Wd), (250, rz - Wd)], "taxi"))
    for k in range(3):
        hx = -240 + k * 70
        p.add_box(Box(hx, az - 60, 1, 0, 26, 18, 12, shade=1.05, style="hangar", roof=4.5,
                      label=f"HANGAR {k + 1}", label_face="v+"), check=False)
    p.add_box(Box(110, az - 40, 1, 0, 3.5, 3.5, 16, shade=1.1, style="flat", seed=5), check=False)
    sc.boxes.append(Box(110, az - 40, 1, 0, 5.0, 5.0, 20.5, y0=16, style="glass", shade=1.0))
    sc.boxes.append(Box(110, az - 40, 1, 0, 5.6, 5.6, 21.1, y0=20.5, style="plain", shade=0.8, antenna=True))
    for k, (px, pz, a) in enumerate(((-120, az - 10, 0.3), (-40, az - 2, -0.2), (40, az - 14, 2.9))):
        ux, uz = math.cos(a), math.sin(a)
        vx, vz = -uz, ux
        sc.boxes.append(Box(px, pz, ux, uz, 9.0, 1.3, 3.4, y0=1.0, shade=1.35, style="plain"))     # fuselage
        sc.boxes.append(Box(px + ux * 1.0, pz + uz * 1.0, ux, uz, 1.8, 10.0, 2.3, y0=2.0, shade=1.2,
                            style="plain"))                                                      # wings
        sc.boxes.append(Box(px - ux * 7.6, pz - uz * 7.6, ux, uz, 1.1, 3.6, 3.3, y0=2.9, shade=1.2,
                            style="plain"))                                                      # tailplane
        sc.boxes.append(Box(px - ux * 7.9, pz - uz * 7.9, ux, uz, 1.3, 0.15, 6.4, y0=3.3, shade=1.2,
                            style="plain"))                                                      # fin
        p.claim(px, pz, 12)
    sc.props.append(("windsock", 300.0, rz - Wd - 12, (0.6,)))


def _country(p, rnd):
    sc, t = p.sc, p.t
    x0, z0, x1, z1 = p.bbox
    # fields in a loose patchwork
    for _ in range(170):
        cx, cz = rnd.uniform(x0 - 380, x1 + 380), rnd.uniform(z0 - 380, z1 + 380)
        a = rnd.uniform(-0.5, 0.5)
        ux, uz = math.cos(a), math.sin(a)
        hu, hv = rnd.uniform(30, 60), rnd.uniform(24, 46)
        if not p.rect_clear(cx, cz, ux, uz, hu, hv, 14):
            continue
        cl = p.cells(cx, cz, ux, uz, hu, hv, 2)
        if not p.free(cl):
            continue
        p.occ.update(cl)
        vx, vz = -uz, ux
        pts = [(cx + ux * hu * su + vx * hv * sv, cz + uz * hu * su + vz * hv * sv)
               for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        kind = rnd.choice(("field_a", "field_b", "field_b"))
        sc.decals.append((pts, kind))
        sc.fields.append((cx, cz, ux, uz, hu, hv, kind))
        if kind == "field_a" and rnd.random() < 0.5:           # hay bales on the cut field
            for _ in range(rnd.randint(3, 7)):
                bu, bv = rnd.uniform(-hu + 4, hu - 4), rnd.uniform(-hv + 4, hv - 4)
                sc.plants.append((cx + ux * bu + vx * bv, cz + uz * bu + vz * bv, rnd.random(), 1.0, "bale"))
        if rnd.random() < 0.35:                               # fence round it
            sc.props.append(("fence", cx, cz, (pts,)))
    # farms: a barn, a silo and a farmhouse
    farms = 0
    for _ in range(200):
        if farms >= 7:
            break
        x, z = rnd.uniform(x0 - 250, x1 + 250), rnd.uniform(z0 - 250, z1 + 250)
        a = rnd.uniform(0, math.pi)
        ux, uz = math.cos(a), math.sin(a)
        barn = Box(x, z, ux, uz, 11, 7, 7, shade=0.55, style="barn", roof=4.5, seed=farms)
        if p.add_box(barn, margin=24, pad=6):
            farms += 1
            vx, vz = -uz, ux
            sc.plants.append((x + vx * 12, z + vz * 12, 0.5, 1.0, "silo"))
            p.add_box(Box(x - ux * 22, z - uz * 22, ux, uz, 6, 5, 5, shade=1.4, style="flat", roof=3,
                          seed=farms + 30), margin=20)
            for _ in range(3):
                p.add_plant(x + rnd.uniform(-25, 25), z + rnd.uniform(-25, 25), "round", rnd.uniform(0.9, 1.4))
    # wind turbines along the far ridge
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    for k in range(16):
        a = 0.4 + k * 0.36
        for _ in range(10):
            r = rnd.uniform(380, 560)
            x, z = cx + math.cos(a) * r, cz + math.sin(a) * r
            if p.far_dist(x, z) > 90:
                sc.props.append(("turbine", x, z, (rnd.uniform(44, 54), rnd.uniform(0, 6.3), 0.9)))
                break


def _forest(p, rnd):
    sc, t = p.sc, p.t
    x0, z0, x1, z1 = p.bbox
    # a deeper wood beyond the trackside trees
    for _ in range(700):
        x, z = rnd.uniform(x0 - 200, x1 + 200), rnd.uniform(z0 - 200, z1 + 200)
        d = p.far_dist(x, z)
        if 70 < d < 200:
            p.add_plant(x, z, "pine", rnd.uniform(1.0, 1.7), margin=20)
    for _ in range(26):                                       # mossy boulders
        x, z = rnd.uniform(x0 - 60, x1 + 60), rnd.uniform(z0 - 60, z1 + 60)
        p.add_box(rock(x, z, rnd.uniform(1.8, 3.6), rnd.uniform(1.8, 3.5), rnd), margin=10, pad=1)
    for _ in range(4):                                        # cabins in clearings
        for _ in range(40):
            x, z = rnd.uniform(x0, x1), rnd.uniform(z0, z1)
            a = rnd.uniform(0, math.pi)
            if p.add_box(Box(x, z, math.cos(a), math.sin(a), 5.5, 4, 3.4, shade=0.5, style="barn", roof=2.6,
                             seed=rnd.randrange(99)), margin=18, pad=8):
                break


def _cliffs(p, rnd):
    sc, t = p.sc, p.t
    # rock faces on the inside of the hairpins and along some straights
    for mid, sign in p.corners():
        for k in range(rnd.randint(1, 3)):
            r = rnd.uniform(6, 12)
            off = -sign * (p.hw + r + rnd.uniform(8, 22))      # the inside of the corner
            x, z = p.pt(mid + rnd.randint(-6, 6), off)
            p.add_box(rock(x, z, r, rnd.uniform(8, 20), rnd), margin=6, pad=1)
    x0, z0, x1, z1 = p.bbox
    for _ in range(170):
        x, z = rnd.uniform(x0 - 260, x1 + 260), rnd.uniform(z0 - 260, z1 + 260)
        d = p.far_dist(x, z)
        if 45 < d < 260:
            if rnd.random() < 0.55:
                r = rnd.uniform(10, 26)
                p.add_box(rock(x, z, r, rnd.uniform(14, 44), rnd), margin=20, pad=2)
            else:
                p.add_plant(x, z, "pine", rnd.uniform(1.0, 1.5), margin=30)


BUILDERS = {"CITY": _city, "BEACH": _beach, "OVAL": _oval, "STADIUM": _stadium, "PADDOCK": _paddock,
            "AIRFIELD": _airfield, "COUNTRY": _country, "FOREST": _forest, "CLIFFS": _cliffs}
