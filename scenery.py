"""Track-side scenery, generated deterministically per track.

Every circuit has a setting (envs.py): the city, the seafront, the oval... which decides the
buildings, props, walls and ground shapes around it. On top of that come the generic pieces
every track gets: tyre walls (or guard rails) on the outside of corners, floodlights, the start
gantry, the main grandstand and the painted grid boxes.
"""
import math
import random
import zlib

import envs


class Scenery:
    def __init__(self, track):
        self.track = track
        seed = 0
        if "#" in track.name:
            try:
                seed = int(track.name.split("#")[1])
            except ValueError:
                seed = 0
        self.env = envs.env_for(track.name, seed)
        self.style = envs.STYLE[self.env]
        rnd = random.Random(zlib.crc32(track.name.encode()))
        t = track
        n = t.n
        hw = t.width / 2

        # spatial hash of the centre line so scenery never lands on (or next to) road
        cell = 24.0
        grid = {}
        for i, (x, z) in enumerate(t.center):
            grid.setdefault((int(x // cell), int(z // cell)), []).append(i)

        def clear_of_track(x, z, margin):
            gx, gz = int(x // cell), int(z // cell)
            lim = (hw + margin) ** 2
            for ix in (gx - 1, gx, gx + 1):
                for iz in (gz - 1, gz, gz + 1):
                    for i in grid.get((ix, iz), ()):
                        cx, cz = t.center[i]
                        if (cx - x) ** 2 + (cz - z) ** 2 < lim:
                            return False
            return True

        # which samples are corners (and which way they turn)
        win = 6
        self.corner = [0] * n
        for i in range(n):
            turn = sum(math.remainder(t.heading[(i + k + 1) % n] - t.heading[(i + k) % n], 2 * math.pi)
                       for k in range(-win, win))
            if abs(turn) > 0.22:
                self.corner[i] = 1 if turn > 0 else -1    # +1 = left-hander

        self.plants = []        # (x, z, variant 0..1, scale, kind or None = the surface's flora)
        self.boxes = []         # envs.Box
        self.props = []         # (kind, x, z, data)
        self.walls = []         # (p0, p1, height, colour index, catch fence)
        self.decals = []        # (points, colour key)
        self.fields = []        # farmland: (cx, cz, ux, uz, hu, hv, kind) for the crop rows
        self.stands = []        # ([(front, back)], crowd per segment)
        self.sea = None         # shoreline points (water on the -z side)
        self.lamp_style = "flood"
        self.stand_side = 1 if self.corner[5] <= 0 else -1

        # tyre walls (or guard rails) on the outside of corners, in 2-sample blocks
        self.barriers = []      # (list of (x, z) points, colour index, mid x, mid z)
        self.barrier_style = self.style["barriers"]
        start_zone = set((k % n) for k in range(-40, 12))
        if self.barrier_style:
            for i in range(0, n, 2):
                c = self.corner[i]
                idxs = [i, (i + 1) % n, (i + 2) % n]
                if not c or any(self.corner[j] != c for j in idxs) or i in start_zone:
                    continue
                off = (hw + 5.0) * (1 if c > 0 else -1)          # left turn -> outside is right
                pts = []
                for j in idxs:
                    (x, z), (rx, rz) = t.center[j], t.right[j]
                    pts.append((x + rx * off, z + rz * off))
                if all(clear_of_track(px, pz, 3.5) for px, pz in pts):
                    self.barriers.append((pts, (i // 2) % 2, pts[1][0], pts[1][1]))

        # floodlights every so often, alternating sides (lit at night)
        self.lamps = []         # (x, z, idx, side)
        side = 1
        for i in range(0, n, 14):
            off = side * (hw + 2.5)
            c, r = t.center[i], t.right[i]
            x, z = c[0] + r[0] * off, c[1] + r[1] * off
            if clear_of_track(x, z, 1.5):
                self.lamps.append((x, z, i, side))
            side = -side

        # the setting: buildings, props, walls, ground shapes
        p = envs.Placer(self, rnd)
        for b in self.barriers:
            p.claim(b[2], b[3], 4.0)
        for lp in self.lamps:
            p.claim(lp[0], lp[1], 1.5)
        build = envs.BUILDERS.get(self.env)
        if build:
            build(p, rnd)

        # how brightly each road sample is lit at night
        self.lit = [0.0] * n
        for lp in self.lamps:
            i = lp[2]
            for k in range(-6, 7):
                j = (i + k) % n
                self.lit[j] = max(self.lit[j], 1 - abs(k) / 7)

        # start gantry over the line + the main grandstand along the straight
        self.gantry = 0
        if self.style.get("main_stand", True):
            p.stand(-22, 12, self.stand_side, 10, 22, step=2)
        self.stand = self.stands[0][0] if self.stands else None

        # plants / rocks scattered off the road
        p.scatter_flora(self.style["flora"], self.style["density"]) if self.style["flora"] else \
            p.scatter_flora([(None, 1)], 1.0)

        # painted grid boxes behind the start line
        self.grid_marks = []
        for k in range(6):
            row, col = divmod(k, 2)
            idx = (n - 2 - row * 3 - col) % n
            lane = -3.5 if col == 0 else 3.5
            c, r = t.center[idx], t.right[idx]
            tx, tz = t.tangent[idx]
            cx, cz = c[0] + r[0] * lane + tx * 2.6, c[1] + r[1] * lane + tz * 2.6
            quad = []
            for u, v in ((-1.3, 0), (1.3, 0), (1.3, 0.35), (-1.3, 0.35)):
                quad.append((cx + r[0] * u + tx * v, cz + r[1] * u + tz * v))
            self.grid_marks.append(quad)
