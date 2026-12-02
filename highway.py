"""Free roam: an endless highway with traffic, through cities, along the coast, through pine
forest, farmland and desert.

The road is a ring buffer of track samples with the same interface as a circuit (center, right,
tangent, heading, nearest...), so the cars, the physics and the renderer drive on it unchanged.
New road is laid ahead of the player and the oldest falls away behind, so it never ends; each
chunk of road brings the scenery of the region it runs through.
"""
import math
import random

from config import SEG_LEN, clamp
from envs import Box, rock

LANE = 4.0
#   fwd / back: lanes your way / the other way; median: half-width of the central reserve
ROADS = {
    "MOTORWAY": dict(fwd=3, back=3, median=1.4, shoulder=3.2, barrier=True,
                     desc="THREE LANES EACH WAY, A BARRIER DOWN THE MIDDLE."),
    "ONE-WAY": dict(fwd=4, back=0, median=0.0, shoulder=3.0, barrier=False,
                    desc="FOUR LANES, ALL GOING YOUR WAY."),
    "TWO-WAY": dict(fwd=2, back=2, median=0.0, shoulder=2.6, barrier=False,
                    desc="ONCOMING TRAFFIC IN THE NEXT LANE. CAREFUL."),
}
ROAD_NAMES = list(ROADS)
TRAFFIC = {"LIGHT": 230.0, "NORMAL": 135.0, "HEAVY": 80.0}      # metres between cars in a lane
N = 792                       # samples in the ring buffer (~3.2 km); divides every marking period
CHUNK = 36                    # samples per scenery chunk
AHEAD = 520                   # road kept ready ahead of the player (samples)
BEHIND = 70                   # scenery kept behind (samples)
BIOMES = ("CITY", "COAST", "FOREST", "FARMLAND", "DESERT")
BIOME_NAMES = {"CITY": "DOWNTOWN", "COAST": "COAST ROAD", "FOREST": "PINE FOREST",
               "FARMLAND": "FARMLAND", "DESERT": "THE DESERT"}
CAR_HALF = 1.05


def lane_layout(kind):
    """Lane centres (lateral offsets, + = right), slowest lane first, each way."""
    r = ROADS[kind]
    if kind == "ONE-WAY":
        left = -r["fwd"] * LANE / 2
        fwd = [left + LANE * (k + 0.5) for k in range(r["fwd"])][::-1]
        return fwd, []
    m = r["median"]
    fwd = [m + LANE * (r["fwd"] - 1 - k + 0.5) for k in range(r["fwd"])]
    back = [-(m + LANE * (r["back"] - 1 - k + 0.5)) for k in range(r["back"])]
    return fwd, back


class Highway:
    """The road: a ring buffer that behaves like a (very long) Track."""

    def __init__(self, kind="MOTORWAY", seed=1):
        self.kind = kind
        self.spec = sp = ROADS[kind]
        self.name = "HIGHWAY"
        self.seed = seed
        self.rnd = random.Random(seed)
        self.lanes_fwd, self.lanes_back = lane_layout(kind)
        if kind == "ONE-WAY":
            self.edge_r = self.edge_l = sp["fwd"] * LANE / 2
        else:
            self.edge_r = sp["median"] + sp["fwd"] * LANE
            self.edge_l = sp["median"] + sp["back"] * LANE
        self.half = max(self.edge_r, self.edge_l) + sp["shoulder"]
        self.width = 2 * self.half
        self.wall = self.wall_l = self.wall_r = self.half + 0.4 - CAR_HALF
        self.crossing_ok = True
        self.n = N
        self.center = [(0.0, 0.0)] * N
        self.tangent = [(1.0, 0.0)] * N
        self.right = [(0.0, -1.0)] * N
        self.heading = [0.0] * N
        self.turn = [0.0] * N
        self.curv = [0.0] * N
        self.left_edge = [(0.0, 0.0)] * N
        self.right_edge = [(0.0, 0.0)] * N
        self.markings = self._markings()
        self.head = 0                  # absolute index of the next sample to lay
        self.x = self.z = 0.0
        self.h = 0.0
        self.k = 0.0
        self.k_target = 0.0
        self.seg_left = 60
        self.version = 0
        rnd = random.Random(seed * 7 + 1)
        self.plan = [(0, rnd.choice(BIOMES))]      # (first sample, biome)
        self.scen_head = 0                         # next chunk to decorate
        self.scenery = HighwayScenery(self)
        self.extend(0)

    # ------------------------------------------------------------ track interface
    def nearest(self, x, z, hint=None):
        if hint is None:
            rng = range(N)
        else:
            rng = (i % N for i in range(hint - 40, hint + 41))
        best, bi = 1e18, 0
        cen = self.center
        for i in rng:
            c = cen[i]
            d = (c[0] - x) ** 2 + (c[1] - z) ** 2
            if d < best:
                best, bi = d, i
        c, r = cen[bi], self.right[bi]
        return bi, (x - c[0]) * r[0] + (z - c[1]) * r[1]

    def curvature_ahead(self, idx, count):
        return sum(self.curv[(idx + k) % N] for k in range(count))

    def turn_ahead(self, idx, count):
        return sum(self.turn[(idx + k) % N] for k in range(count))

    def problems(self):
        return []

    # ------------------------------------------------------------ laying road
    def biome_at(self, a):
        while self.plan[-1][0] <= a + 900:          # plan a few regions ahead
            last_start, last = self.plan[-1]
            rnd = random.Random(self.seed * 31 + len(self.plan))
            nxt = rnd.choice([b for b in BIOMES if b != last])
            self.plan.append((last_start + rnd.randint(620, 980), nxt))
        biome = self.plan[0][1]
        for start, b in self.plan:
            if start <= a:
                biome = b
            else:
                break
        return biome

    def next_biome(self, a):
        self.biome_at(a)
        for start, b in self.plan:
            if start > a:
                return start, b
        return None

    def _lay(self):
        i = self.head % N
        rnd = self.rnd
        biome = self.biome_at(self.head)
        if self.seg_left <= 0:
            self.seg_left = rnd.randint(50, 170)
            limit = 0.0019 if biome == "COAST" else 0.0026
            self.k_target = 0.0 if rnd.random() < 0.38 else rnd.uniform(0.0011, limit) * rnd.choice((-1, 1))
        if self.h > 0.35 and self.k_target >= 0:      # keep heading roughly one way: never loops back
            self.k_target = -0.0015
        elif self.h < -0.35 and self.k_target <= 0:
            self.k_target = 0.0015
        self.seg_left -= 1
        self.k += clamp(self.k_target - self.k, -0.00004, 0.00004)
        dh = self.k * SEG_LEN
        self.h += dh
        self.x += math.cos(self.h) * SEG_LEN
        self.z += math.sin(self.h) * SEG_LEN
        tx, tz = math.cos(self.h), math.sin(self.h)
        self.center[i] = (self.x, self.z)
        self.tangent[i] = (tx, tz)
        self.right[i] = (tz, -tx)
        self.heading[i] = self.h
        self.turn[(i - 1) % N] = dh
        self.curv[(i - 1) % N] = abs(dh)
        self.turn[i] = dh
        self.curv[i] = abs(dh)
        hw = self.half
        self.left_edge[i] = (self.x - tz * hw, self.z + tx * hw)
        self.right_edge[i] = (self.x + tz * hw, self.z - tx * hw)
        self.head += 1

    def extend(self, player_abs):
        """Lay road (and its scenery) until there's AHEAD samples in front of player_abs."""
        changed = False
        while self.head < player_abs + AHEAD + CHUNK:
            self._lay()
        while self.scen_head + CHUNK + 3 <= self.head:     # scenery needs the road past its end
            self.scenery.add_chunk(self.scen_head)
            self.scen_head += CHUNK
            changed = True
        if self.scenery.drop_before(player_abs - BEHIND):
            changed = True
        if changed:
            self.scenery.rebuild()
            self.version += 1
        return changed

    def point(self, a, lat):
        """World point at absolute (fractional) sample a, lat to the right; plus the heading."""
        i0 = int(math.floor(a))
        u = a - i0
        (x0, z0), (x1, z1) = self.center[i0 % N], self.center[(i0 + 1) % N]
        h0, h1 = self.heading[i0 % N], self.heading[(i0 + 1) % N]
        h = h0 + (h1 - h0) * u
        x, z = x0 + (x1 - x0) * u, z0 + (z1 - z0) * u
        return x + math.sin(h) * lat, z - math.cos(h) * lat, h

    def abs_of(self, i, ref):
        """Absolute sample of buffer index i, the one nearest the absolute sample ref."""
        d = (i - ref) % N
        if d > N // 2:
            d -= N
        return ref + d

    def _markings(self):
        """Painted lines: [(lateral from, lateral to, "solid" / "dash" / "median")]."""
        sp = self.spec
        out = []
        er, el = self.edge_r, self.edge_l
        out.append((er - 0.42, er - 0.12, "solid"))
        out.append((-el + 0.12, -el + 0.42, "solid"))
        if self.kind == "MOTORWAY":
            m = sp["median"]
            out.append((-m + 0.38, m - 0.38, "median"))
            out.append((m + 0.12, m + 0.38, "solid"))
            out.append((-m - 0.38, -m - 0.12, "solid"))
            for k in range(1, sp["fwd"]):
                b = m + LANE * k
                out.append((b - 0.13, b + 0.13, "dash"))
                out.append((-b - 0.13, -b + 0.13, "dash"))
        elif self.kind == "TWO-WAY":
            out.append((-0.42, -0.16, "solid"))
            out.append((0.16, 0.42, "solid"))
            for b in (LANE, -LANE):
                out.append((b - 0.13, b + 0.13, "dash"))
        else:
            for k in range(1, sp["fwd"]):
                b = -er + LANE * k
                out.append((b - 0.13, b + 0.13, "dash"))
        return out


# ---------------------------------------------------------------- scenery, a chunk at a time
SIGN_WORDS = ("CENTRAL", "NORTH", "AIRPORT", "HARBOUR", "OLD TOWN", "RING ROAD", "WEST", "STADIUM")


class HighwayScenery:
    """Scenery for the road that exists right now, generated chunk by chunk.

    Same attributes as a circuit's Scenery, so the renderer draws it the same way."""
    env = "HIGHWAY"
    style = dict(backdrop="hills", flora=None, density=0.0, barriers="rail", posts=True)

    def __init__(self, road):
        self.road = road
        self.track = road
        self.chunks = {}              # first sample -> lists
        self.lamp_style = "street"
        self.stands = []
        self.sea = None
        self.fields = []
        self.gantry = None
        self.grid_marks = []
        self.barrier_style = "rail"
        self.stand_side = 1
        self.corner = [0] * N
        self.lit = [0.0] * N
        self.version = 0
        self.plants, self.boxes, self.props, self.walls, self.decals = [], [], [], [], []
        self.lamps, self.barriers, self.glint_pts = [], [], []

    def drop_before(self, a):
        old = [k for k in self.chunks if k + CHUNK < a]
        for k in old:
            del self.chunks[k]
        return bool(old)

    def rebuild(self):
        keys = sorted(self.chunks)
        for name in ("plants", "boxes", "props", "walls", "decals", "lamps", "barriers", "glint_pts"):
            setattr(self, name, [x for k in keys for x in self.chunks[k][name]])
        lit = [0.0] * N
        for lp in self.lamps:
            i = lp[2]
            for k in range(-6, 7):
                j = (i + k) % N
                lit[j] = max(lit[j], 1 - abs(k) / 7)
        self.lit = lit
        self._render_cache = None
        self.version += 1

    # ------------------------------------------------------------ one chunk
    def add_chunk(self, a0):
        road = self.road
        rnd = random.Random(road.seed * 1000003 + a0)
        biome = road.biome_at(a0 + CHUNK // 2)
        c = {name: [] for name in ("plants", "boxes", "props", "walls", "decals", "lamps", "barriers",
                                   "glint_pts")}
        hw = road.half
        P = road.point

        # guard rails (or the city's concrete) along both edges, a barrier down the middle
        for a in range(a0, a0 + CHUNK, 2):
            for side in (-1, 1):
                off = side * (hw + 0.4)
                if biome == "CITY":
                    p0, p1 = P(a, off)[:2], P(a + 2, off)[:2]
                    c["walls"].append((p0, p1, 1.1, 0, False))
                else:
                    pts = [P(a + k, off)[:2] for k in range(3)]
                    c["barriers"].append((pts, 0, pts[1][0], pts[1][1]))
            if road.spec["barrier"]:
                c["walls"].append((P(a, 0)[:2], P(a + 2, 0)[:2], 0.9, 0, False, 0.0))

        # overhead signs every kilometre or so, a bridge now and then
        km = a0 // 250
        if a0 % 250 < CHUNK and a0 > 120:
            nb = road.next_biome(a0)
            words = [f"{BIOME_NAMES[nb[1]]}  {max(1, round((nb[0] - a0) * SEG_LEN / 1000))} KM"] if nb else []
            words.append(rnd.choice(SIGN_WORDS) + f"  EXIT {km + 3}")
            self._gantry(c, a0 + 10, words)
        elif biome in ("CITY", "FARMLAND") and rnd.random() < 0.12:
            self._bridge(c, a0 + rnd.randint(6, CHUNK - 6), rnd)
        if a0 % 250 >= 125 and a0 % 250 < 125 + CHUNK:
            x, z, h = P(a0 + 4, hw + 2.2)
            c["boxes"].append(Box(x, z, math.sin(h), -math.cos(h), 0.9, 0.12, 1.9, y0=1.1, style="board",
                                  label=f"{km + 1}", label_face="v-", shade=1.6))

        getattr(self, "_" + biome.lower())(c, a0, rnd)
        self.chunks[a0] = c

    def _gantry(self, c, a, words):
        road = self.road
        x, z, h = road.point(a, 0)
        rx, rz = math.sin(h), -math.cos(h)
        span = road.half + 1.2
        c["boxes"].append(Box(x, z, rx, rz, span, 0.4, 8.6, y0=7.8, style="plain", shade=0.8))
        for s in (-1, 1):
            px, pz, _ = road.point(a, s * span)
            c["boxes"].append(Box(px, pz, rx, rz, 0.35, 0.35, 8.6, style="plain", shade=0.8))
        for k, text in enumerate(words[:2]):
            lat = road.edge_r - 3.2 - k * 6.4 if road.kind != "ONE-WAY" else 4.0 - k * 7.0
            sx, sz, _ = road.point(a - 0.1, lat)
            c["boxes"].append(Box(sx, sz, rx, rz, 2.9, 0.12, 9.7, y0=6.9, style="sign", label=text,
                                  label_face="v-", shade=0.45))

    def _bridge(self, c, a, rnd):
        road = self.road
        x, z, h = road.point(a, 0)
        rx, rz = math.sin(h), -math.cos(h)
        span = road.half + 9
        c["boxes"].append(Box(x, z, rx, rz, span, 4.2, 8.4, y0=6.9, style="deck", shade=1.05))
        for lat in (-(road.half + 3.0), road.half + 3.0) + ((0.0,) if road.spec["barrier"] else ()):
            px, pz, _ = road.point(a, lat)
            c["boxes"].append(Box(px, pz, rx, rz, 0.8, 1.8, 6.9, style="plain", shade=0.9))

    # ------------------------------------------------------------ the regions
    def _city(self, c, a0, rnd):
        road = self.road
        hw = road.half
        P = road.point
        for a in range(a0 + 3, a0 + CHUNK, 10):
            side = 1 if (a // 10) % 2 else -1
            x, z, _ = P(a, side * (hw + 0.9))
            c["lamps"].append((x, z, a % N, side))
            if road.spec["barrier"] and (a // 10) % 3 == 0:
                x, z, _ = P(a, 0.0)
                c["lamps"].append((x, z, a % N, 0))
        self._strips(c, a0, [(hw + 1.0, hw + 70, "apron")])
        for side in (-1, 1):
            a = a0 + rnd.randint(0, 4)
            while a < a0 + CHUNK:
                w, d = rnd.uniform(8, 15), rnd.uniform(8, 14)
                x, z, h = P(a, side * (hw + 7 + d))
                tall = rnd.random() < 0.35
                c["boxes"].append(Box(x, z, math.cos(h), math.sin(h), w, d,
                                      rnd.uniform(40, 86) if tall else rnd.uniform(14, 34),
                                      shade=rnd.uniform(0.75, 1.3), style="office" if tall or rnd.random() < 0.4
                                      else "flat", seed=rnd.randrange(1 << 30), antenna=tall and rnd.random() < 0.4))
                if rnd.random() < 0.7:                    # a second row behind, often taller
                    x2, z2, _ = P(a, side * (hw + 7 + 2 * d + 18))
                    c["boxes"].append(Box(x2, z2, math.cos(h), math.sin(h), w, rnd.uniform(9, 14),
                                          rnd.uniform(30, 95), shade=rnd.uniform(0.7, 1.25), style="office",
                                          seed=rnd.randrange(1 << 30), antenna=rnd.random() < 0.3))
                a += int((2 * w + rnd.uniform(4, 10)) / SEG_LEN)

    def _coast(self, c, a0, rnd):
        road = self.road
        hw = road.half
        P = road.point
        self._strips(c, a0, [(hw + 9, hw + 40, "sand"), (hw + 38, hw + 44, "wet"), (hw + 43, hw + 420, "sea")],
                     side=1)
        for _ in range(26):                                  # glints on the water
            a = a0 + rnd.uniform(0, CHUNK)
            x, z, _ = P(a, hw + 50 + rnd.random() ** 1.6 * 320)
            c["glint_pts"].append((x, z, rnd.uniform(0, 6.3), rnd.uniform(0.6, 1.8)))
        for a in range(a0, a0 + CHUNK, 3):
            if rnd.random() < 0.75:
                x, z, _ = P(a + rnd.uniform(0, 2), hw + rnd.uniform(4, 9))
                c["plants"].append((x, z, rnd.random(), rnd.uniform(0.9, 1.3), "palm"))
            if rnd.random() < 0.3:
                x, z, _ = P(a + rnd.uniform(0, 2), hw + rnd.uniform(15, 34))
                c["plants"].append((x, z, rnd.random(), 1.0, "umbrella"))
            if rnd.random() < 0.8:
                x, z, _ = P(a + rnd.uniform(0, 2), -(hw + rnd.uniform(6, 40)))
                c["plants"].append((x, z, rnd.random(), rnd.uniform(0.85, 1.35), "palm" if rnd.random() < 0.8 else "bush"))
        if rnd.random() < 0.3:
            x, z, _ = P(a0 + 18, hw + 22)
            c["plants"].append((x, z, 0.5, 1.0, "lifeguard"))
        for _ in range(2):
            x, z, _ = P(a0 + rnd.uniform(0, CHUNK), hw + rnd.uniform(140, 380))
            c["props"].append(("boat", x, z, (rnd.uniform(0, 6.3), rnd.uniform(0.8, 1.4))))
        if rnd.random() < 0.06:
            x, z, _ = P(a0 + 18, hw + 160)
            c["props"].append(("lighthouse", x, z, (34.0,)))
            c["boxes"].append(rock(x - 4, z + 3, 9, 4.5, rnd))
        for _ in range(3):                                   # white villas up the hill
            x, z, h = P(a0 + rnd.uniform(0, CHUNK), -(hw + rnd.uniform(46, 110)))
            c["boxes"].append(Box(x, z, math.cos(h), math.sin(h), rnd.uniform(5, 9), rnd.uniform(5, 8),
                                  rnd.uniform(4, 8), shade=rnd.uniform(1.2, 1.45), style="flat",
                                  seed=rnd.randrange(1 << 30)))

    def _forest(self, c, a0, rnd):
        road = self.road
        hw = road.half
        P = road.point
        for a in range(a0, a0 + CHUNK, 1):
            for side in (-1, 1):
                if rnd.random() < 0.85:
                    off = hw + 5 + rnd.random() ** 1.5 * 120
                    x, z, _ = P(a + rnd.uniform(0, 1), side * off)
                    c["plants"].append((x, z, rnd.random(), rnd.uniform(0.9, 1.6), "pine"))
        if rnd.random() < 0.3:
            x, z, _ = P(a0 + rnd.uniform(0, CHUNK), rnd.choice((-1, 1)) * (hw + rnd.uniform(9, 30)))
            c["boxes"].append(rock(x, z, rnd.uniform(2, 4), rnd.uniform(2, 4), rnd))

    def _farmland(self, c, a0, rnd):
        road = self.road
        hw = road.half
        P = road.point
        for side in (-1, 1):
            lat0 = hw + rnd.uniform(10, 18)
            depth = rnd.uniform(50, 110)
            kind = rnd.choice(("field_a", "field_b", "field_b"))
            self._strips(c, a0, [(lat0, lat0 + depth, kind)], side=side, step=CHUNK // 3, inset=2)
            if kind == "field_a" and rnd.random() < 0.6:
                for _ in range(rnd.randint(2, 6)):
                    x, z, _ = P(a0 + rnd.uniform(2, CHUNK - 2), side * (lat0 + rnd.uniform(5, depth - 5)))
                    c["plants"].append((x, z, rnd.random(), 1.0, "bale"))
            for a in range(a0, a0 + CHUNK, 4):               # a hedge of trees along the field
                if rnd.random() < 0.5:
                    x, z, _ = P(a + rnd.uniform(0, 3), side * (lat0 - 4))
                    c["plants"].append((x, z, rnd.random(), rnd.uniform(0.8, 1.3), "round"))
        if rnd.random() < 0.25:
            side = rnd.choice((-1, 1))
            x, z, h = P(a0 + 18, side * (hw + rnd.uniform(60, 120)))
            c["boxes"].append(Box(x, z, math.cos(h + 0.4), math.sin(h + 0.4), 11, 7, 7, shade=0.55, style="barn",
                                  roof=4.5, seed=a0))
            sx, sz, _ = P(a0 + 18, side * (hw + rnd.uniform(130, 140)))
            c["plants"].append((sx, sz, 0.5, 1.0, "silo"))
        if rnd.random() < 0.5:
            x, z, _ = P(a0 + rnd.uniform(0, CHUNK), rnd.choice((-1, 1)) * (hw + rnd.uniform(160, 320)))
            c["props"].append(("turbine", x, z, (rnd.uniform(44, 54), rnd.uniform(0, 6.3), 0.9)))

    def _desert(self, c, a0, rnd):
        road = self.road
        hw = road.half
        P = road.point
        self._strips(c, a0, [(hw + 2, hw + 380, "dune")], side=1)
        self._strips(c, a0, [(hw + 2, hw + 380, "dune")], side=-1)
        for a in range(a0, a0 + CHUNK, 2):
            for side in (-1, 1):
                if rnd.random() < 0.22:
                    x, z, _ = P(a + rnd.uniform(0, 2), side * (hw + rnd.uniform(6, 90)))
                    c["plants"].append((x, z, rnd.random(), rnd.uniform(0.8, 1.4),
                                        "cactus" if rnd.random() < 0.7 else ("dead" if rnd.random() < 0.5 else "bush")))
        if rnd.random() < 0.55:
            side = rnd.choice((-1, 1))
            x, z, _ = P(a0 + rnd.uniform(0, CHUNK), side * (hw + rnd.uniform(70, 260)))
            c["boxes"].append(rock(x, z, rnd.uniform(14, 34), rnd.uniform(18, 48), rnd))

    def _strips(self, c, a0, bands, side=None, step=3, inset=0):
        P = self.road.point
        sides = (-1, 1) if side is None else (side,)
        for sd in sides:
            for lat0, lat1, key in bands:
                pts = [P(a, sd * lat0)[:2] for a in range(a0 + inset, a0 + CHUNK - inset + 1, step)]
                pts += [P(a, sd * lat1)[:2] for a in range(a0 + CHUNK - inset, a0 + inset - 1, -step)]
                c["decals"].append((pts, key))


# ---------------------------------------------------------------- traffic
#   half length, half width, cruising speed range (units/s), how common
KINDS = {
    "SEDAN": (2.35, 0.98, (30.0, 38.0), 6),
    "HATCH": (2.05, 0.95, (29.0, 36.0), 4),
    "VAN": (2.6, 1.05, (27.0, 33.0), 2),
    "TRUCK": (6.3, 1.28, (23.0, 28.0), 2),
    "BUS": (6.0, 1.26, (24.0, 29.0), 1),
}
KIND_LIST = [k for k, v in KINDS.items() for _ in range(v[3])]
# paint: (body, outline, glass): light and dark greys, never the player's white
PAINTS = [((200, 200, 200), (40, 40, 40), (30, 30, 30)), ((150, 150, 150), (30, 30, 30), (24, 24, 24)),
          ((104, 104, 104), (200, 200, 200), (20, 20, 20)), ((68, 68, 68), (170, 170, 170), (14, 14, 14)),
          ((172, 172, 172), (20, 20, 20), (28, 28, 28))]
ENGINE_OF = {"SEDAN": "V6", "HATCH": "I4", "VAN": "V6", "TRUCK": "V8", "BUS": "V8"}


class Vehicle:
    """A car, van, truck or bus in the traffic. Quacks enough like a Car for the renderer."""

    def __init__(self, kind, dirn, lane, a, v, rnd):
        self.kind = kind
        self.half_l, self.half_w, (lo, hi), _ = KINDS[kind]
        self.dir = dirn
        self.lane = lane
        self.lat = 0.0
        self.s = a                     # absolute sample position (fractional)
        self.v_des = rnd.uniform(lo, hi)
        self.v = min(v, self.v_des) if v is not None else self.v_des * rnd.uniform(0.9, 1.0)
        self.is_player = False
        self.human = None
        self.name = kind
        k = rnd.randrange(len(PAINTS))
        self.paint = PAINTS[k] + ((150, 150, 150),)
        self.build = {"body": kind, "livery": f"T{k}", "engine": ENGINE_OF[kind]}
        self.x = self.z = self.a = 0.0
        self.roll = self.pitch = 0.0
        self.braking = False
        self.off_track = False
        self.drifting = False
        self.slip = 0.0
        self.throttle_in = 0.6
        self.lift_t = 9.0
        self.change = None             # (from lat, to lat, progress 0..1, seconds)
        self.think = rnd.uniform(0, 1.0)
        self.honk_t = 0.0
        self.crashed = False
        self.passed = set()

    @property
    def speed(self):
        return self.v

    @property
    def rpm(self):
        return 900 + 5200 * clamp(self.v / 45.0, 0, 1)


class Traffic:
    def __init__(self, road, density="NORMAL", seed=1):
        self.road = road
        self.spacing = TRAFFIC.get(density, TRAFFIC["NORMAL"]) / SEG_LEN       # in samples
        self.rnd = random.Random(seed * 13 + 5)
        self.vehicles = []
        self.events = []               # ("horn" / "whoosh", vehicle) for the sound
        self.lanes = {1: road.lanes_fwd, -1: road.lanes_back}

    def lane_lat(self, dirn, lane):
        return self.lanes[dirn][lane]

    def populate(self, centre, players):
        """Fill the road around centre (absolute sample) at the start of a run."""
        for dirn, lanes in self.lanes.items():
            for lane in range(len(lanes)):
                a = centre - 60 + self.rnd.uniform(0, self.spacing)
                while a < centre + 130:
                    if all(abs(a - p.progress) > 9 or abs(self.lane_lat(dirn, lane) - p.lat) > 3 for p in players):
                        self.spawn(dirn, lane, a)
                    a += self.spacing * self.rnd.uniform(0.6, 1.4)

    def spawn(self, dirn, lane, a, v=None):
        kind = self.rnd.choice(KIND_LIST)
        if kind in ("TRUCK", "BUS") and lane >= 2:
            kind = "SEDAN"
        veh = Vehicle(kind, dirn, lane, a, v, self.rnd)
        veh.lat = self.lane_lat(dirn, lane)
        if lane == len(self.lanes[dirn]) - 1 and len(self.lanes[dirn]) > 1:
            veh.v_des *= 1.12            # the fast lane
        elif lane == 0:
            veh.v_des *= 0.93
        if veh.v > veh.v_des:
            veh.v = veh.v_des
        self._place(veh)
        self.vehicles.append(veh)
        return veh

    def _place(self, veh):
        x, z, h = self.road.point(veh.s, veh.lat)
        veh.x, veh.z = x, z
        yaw = 0.0
        if veh.change:
            f, t_, u, secs = veh.change
            yaw = math.atan2((t_ - f) * 1.5 / secs * (u * (1 - u) * 4), max(veh.v, 5.0)) * veh.dir
        veh.a = h + (math.pi if veh.dir < 0 else 0.0) - yaw

    def _lane_of(self, dirn, lat):
        lanes = self.lanes[dirn]
        return min(range(len(lanes)), key=lambda k: abs(lanes[k] - lat)) if lanes else 0

    def _gap(self, veh, dirn, lat, players, ahead=True):
        """(distance in units to the nearest thing ahead/behind in that lane, its speed)."""
        best, sp = 1e9, None
        for o in self.vehicles:
            if o is veh or o.dir != dirn or abs(o.lat - lat) > veh.half_w + o.half_w + 0.4:
                continue
            rel = (o.s - veh.s) * dirn * SEG_LEN           # + = ahead of veh
            if (rel <= 0) if ahead else (rel >= 0):
                continue
            d = abs(rel) - veh.half_l - o.half_l
            if d < best:
                best, sp = d, o.v
        for p in players:
            if abs(p.lat - lat) > veh.half_w + 1.1:
                continue
            d = (p.progress - veh.s) * dirn * SEG_LEN
            if not ahead:
                d = -d
            if d <= 0:
                continue
            d -= veh.half_l + 2.4
            if d < best:
                tx, tz = self.road.tangent[p.idx]
                best, sp = d, (p.vx * tx + p.vz * tz) * dirn
        return best, sp

    def update(self, dt, players, centre_lo, centre_hi):
        rnd = self.rnd
        self.events.clear()
        for veh in self.vehicles:
            if veh.crashed:
                veh.v = max(0.0, veh.v - 25 * dt)
                veh.s += veh.dir * veh.v * dt / SEG_LEN
                veh.braking = True
                self._place(veh)
                continue
            gap, lead_v = self._gap(veh, veh.dir, veh.lat, players)
            if veh.change:
                f, t_, u, secs = veh.change
                g2, v2 = self._gap(veh, veh.dir, t_, players)
                if g2 < gap:
                    gap, lead_v = g2, v2
            # intelligent driver model: keep a safe time gap, brake for whatever's ahead
            a_max = 1.3 if veh.kind in ("TRUCK", "BUS") else 2.4
            T = 1.5 if veh.kind in ("TRUCK", "BUS") else 1.1
            v = veh.v
            acc = a_max * (1 - (v / veh.v_des) ** 4)
            if gap < 1e8:
                dv = v - (lead_v if lead_v is not None else 0.0)
                s_star = 3.0 + max(0.0, v * T + v * dv / (2 * math.sqrt(a_max * 4.0)))
                acc -= a_max * (s_star / max(gap, 0.3)) ** 2
            acc = max(acc, -32.0)
            veh.braking = acc < -2.5
            if acc < -9 and veh.honk_t <= 0 and gap < 30:
                for p in players:              # cut up by a player: lean on the horn
                    if abs(p.lat - veh.lat) < 2.6 and 0 < (p.progress - veh.s) * veh.dir * SEG_LEN < 40:
                        self.events.append(("horn", veh))
                        veh.honk_t = 4.0
                        break
            veh.honk_t -= dt
            veh.v = max(0.0, v + acc * dt)
            veh.throttle_in = clamp(acc / a_max + 0.3, 0.0, 1.0)
            veh.s += veh.dir * veh.v * dt / SEG_LEN
            # lane changes: pass slower traffic, move back over when it's clear
            veh.think -= dt
            if veh.change:
                f, t_, u, secs = veh.change
                u += dt / secs
                if u >= 1:
                    veh.lat = t_
                    veh.change = None
                else:
                    e = u * u * (3 - 2 * u)
                    veh.lat = f + (t_ - f) * e
                    veh.change = (f, t_, u, secs)
            elif veh.think <= 0:
                veh.think = rnd.uniform(0.6, 1.4)
                lanes = self.lanes[veh.dir]
                want = None
                if gap < 45 and lead_v is not None and lead_v < veh.v_des - 3 and veh.lane + 1 < len(lanes):
                    if not (veh.kind in ("TRUCK", "BUS") and veh.lane >= 1):
                        want = veh.lane + 1
                elif veh.lane > 0 and rnd.random() < 0.35:
                    want = veh.lane - 1
                if want is not None:
                    tl = lanes[want]
                    ga, va = self._gap(veh, veh.dir, tl, players)
                    gb, vb = self._gap(veh, veh.dir, tl, players, ahead=False)
                    need_b = 14 + max(0.0, ((vb or 0) - veh.v)) * 2.2
                    if ga > (30 if want > veh.lane else 70) and gb > need_b:
                        veh.change = (veh.lat, tl, 0.0, rnd.uniform(2.0, 3.0))
                        veh.lane = want
            self._place(veh)
            for p in players:                  # passing close: a whoosh
                if id(p) not in veh.passed and abs(p.progress - veh.s) < 1.0 and abs(p.lat - veh.lat) < 4.2:
                    rel = abs(p.speed - veh.v * veh.dir)
                    if rel > 14:
                        self.events.append(("whoosh", veh))
                    veh.passed.add(id(p))
        # keep the road busy round the players, clear what they've left behind
        lo, hi = centre_lo, centre_hi
        self.vehicles = [v for v in self.vehicles if lo - 70 < v.s < hi + 150]
        for dirn, lanes in self.lanes.items():
            for lane in range(len(lanes)):
                mine = [v.s for v in self.vehicles if v.dir == dirn and v.lane == lane]
                want = (hi + 130 - (lo - 50)) / self.spacing
                if len(mine) >= want:
                    continue
                if rnd.random() > 0.08:
                    continue
                a = hi + rnd.uniform(95, 135)          # out of sight, beyond the haze
                if dirn > 0 and lane == len(lanes) - 1 and rnd.random() < 0.35:
                    a = lo - rnd.uniform(38, 50)       # fast traffic catching you from behind
                if all(abs(a - s) > 10 for s in mine):
                    self.spawn(dirn, lane, a)

    def hit(self, p):
        """The vehicle the player's car overlaps (oriented boxes), if any."""
        hl = 2.3 * p.spec["length"]
        fx, fz = math.cos(p.a), math.sin(p.a)
        for veh in self.vehicles:
            if abs(veh.s - p.progress) > 4.5 or abs(veh.lat - p.lat) > 4.0:
                continue
            gx, gz = math.cos(veh.a), math.sin(veh.a)
            if _obb_overlap(p.x, p.z, fx, fz, hl, 0.98, veh.x, veh.z, gx, gz, veh.half_l, veh.half_w):
                return veh
        return None


def _obb_overlap(ax, az, afx, afz, ahl, ahw, bx, bz, bfx, bfz, bhl, bhw):
    """Separating axis test for two rectangles (centre, forward unit vector, half sizes)."""
    dx, dz = bx - ax, bz - az
    for ux, uz in ((afx, afz), (-afz, afx), (bfx, bfz), (-bfz, bfx)):
        ra = ahl * abs(afx * ux + afz * uz) + ahw * abs(-afz * ux + afx * uz)
        rb = bhl * abs(bfx * ux + bfz * uz) + bhw * abs(-bfz * ux + bfx * uz)
        if abs(dx * ux + dz * uz) > ra + rb:
            return False
    return True
