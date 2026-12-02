"""In-race HUD: position, timing tower, tachometer, minimap, banners, start lights."""
import math

import pygame

from car import LAUNCH_BAND
from config import BLACK, GREEN, GREY, H, RED, SEG_LEN, W, WHITE, blend, clamp, fmt
from ui import ease_out, track_outline

M = 26            # screen margin


class HUD:
    def __init__(self, kit):
        self.kit = kit
        self.gauge_face = self._build_gauge()
        self.mm_track = None
        self.mm_surf = None
        self.needle = 0.0
        self.banners = []          # [text, sub, t, dur, big]
        self.last_pos = None
        self.pos_flash = 0.0
        self.pos_dir = 0
        self.t = 0.0
        self.layers = {}           # cached panel layers: key -> (signature, surface)
        self.tower_t = -1.0
        self.units = "KM/H"
        self.intro = None          # (title, sub): TV-style lower third during the start lights
        self.finish = None         # (position, cars, seconds since) once you take the flag

    def reset(self):
        self.layers.clear()
        self.banners.clear()
        self.finish = None
        self.last_pos = None
        self.pos_flash = 0.0
        self.needle = 0.0

    def banner(self, text, sub="", dur=1.8, big=True):
        self.banners = [b for b in self.banners if b[4] != big]
        self.banners.append([text, sub, 0.0, dur, big])

    # ----------------------------------------------------------- gauge
    GR = 104                       # gauge radius
    A0, A1 = math.radians(225), math.radians(-45)

    def _ang(self, frac):
        return self.A0 + (self.A1 - self.A0) * frac

    def _build_gauge(self):
        k = self.kit
        R = self.GR
        size = R * 2 + 20
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        c = size // 2
        pygame.draw.circle(s, (0, 0, 0, 170), (c, c), R + 8)
        pygame.draw.circle(s, (90, 90, 90, 255), (c, c), R + 8, 1)
        maxk = 8
        for i in range(maxk * 4 + 1):
            frac = i / (maxk * 4)
            a = self._ang(frac)
            major = i % 4 == 0
            red = frac >= 7 / 8
            r0 = R - (16 if major else 8)
            w = 3 if major else (2 if red else 1)
            col = (255, 255, 255) if (major or red) else (130, 130, 130)
            p0 = (c + math.cos(a) * r0, c - math.sin(a) * r0)
            p1 = (c + math.cos(a) * R, c - math.sin(a) * R)
            pygame.draw.line(s, col, p0, p1, w)
            if major:
                num = k.text_surf(str(i // 4), "label", (200, 200, 200))
                rr = R - 30
                s.blit(num, num.get_rect(center=(c + math.cos(a) * rr, c - math.sin(a) * rr)))
        # redline band: hatched white
        for i in range(24):
            frac = 7 / 8 + (1 / 8) * i / 24
            a = self._ang(frac)
            p0 = (c + math.cos(a) * (R + 2), c - math.sin(a) * (R + 2))
            p1 = (c + math.cos(a) * (R + 6), c - math.sin(a) * (R + 6))
            pygame.draw.line(s, (255, 255, 255), p0, p1, 2)
        lab = k.text_surf("x1000 RPM", "tiny", (120, 120, 120), spacing=2)
        s.blit(lab, lab.get_rect(center=(c, c - 38)))
        return s

    def gauge(self, car, in_lights):
        k = self.kit
        s = k.screen
        R = self.GR
        face = self.gauge_face
        rect = face.get_rect(bottomright=(W - M + 8, H - M + 8))
        s.blit(face, rect)
        cx, cy = rect.center
        frac = clamp(car.rpm / 8000.0, 0, 1)
        self.needle += (frac - self.needle) * 0.5
        if in_lights:                       # the launch band: green light in here = perfect start
            lo, hi = LAUNCH_BAND[0] / 8000.0, LAUNCH_BAND[1] / 8000.0
            band = []
            for i in range(11):
                a = self._ang(lo + (hi - lo) * i / 10)
                band.append((cx + math.cos(a) * (R - 11), cy - math.sin(a) * (R - 11)))
            for i in range(10, -1, -1):
                a = self._ang(lo + (hi - lo) * i / 10)
                band.append((cx + math.cos(a) * (R - 21), cy - math.sin(a) * (R - 21)))
            inside = lo <= frac <= hi
            pygame.draw.polygon(s, WHITE if inside else (120, 120, 120), band)
        # lit arc up to the needle
        a_now = self._ang(self.needle)
        steps = max(2, int(self.needle * 18))
        outer, inner = R - 2, R - 7
        poly = []
        for i in range(steps + 1):
            a = self._ang(self.needle * i / steps)
            poly.append((cx + math.cos(a) * outer, cy - math.sin(a) * outer))
        for i in range(steps, -1, -1):
            a = self._ang(self.needle * i / steps)
            poly.append((cx + math.cos(a) * inner, cy - math.sin(a) * inner))
        pygame.draw.polygon(s, WHITE, poly)
        # needle
        tip = (cx + math.cos(a_now) * (R - 10), cy - math.sin(a_now) * (R - 10))
        perp = (math.sin(a_now) * 4, math.cos(a_now) * 4)
        tail = (cx - math.cos(a_now) * 14, cy + math.sin(a_now) * 14)
        pts = [(tail[0] + perp[0], tail[1] + perp[1]), tip, (tail[0] - perp[0], tail[1] - perp[1])]
        pygame.draw.polygon(s, WHITE, pts)
        pygame.draw.aalines(s, BLACK, True, pts)
        pygame.draw.circle(s, (30, 30, 30), (cx, cy), 9)
        pygame.draw.circle(s, WHITE, (cx, cy), 9, 2)
        # shift light
        electric = car.build.get("engine") == "ELECTRIC"
        if car.rpm > 7150 and not electric and (self.t * 12) % 2 < 1.2:
            pygame.draw.circle(s, WHITE, (cx, cy - R + 26), 5)
        # gear + speed
        gear = "N" if in_lights else ("R" if car.reversing else ("E" if electric else str(car.gear + 1)))
        g = pygame.Rect(0, 0, 34, 34)
        g.center = (cx, cy + 34)
        pygame.draw.rect(s, WHITE, g, border_radius=4)
        k.text(gear, g.center, "body", BLACK, anchor="center")
        k.text(f"{self.speed_value(car)}", (cx - 18, cy + 92), "num_m", WHITE, anchor="midright", mono=True)
        k.text(self.units, (cx - 12, cy + 96), "tiny", GREY, anchor="midleft", spacing=2)

    def speedo_compact(self, car, in_lights):
        """Low split-screen views: speed, gear and an RPM strip instead of the dial."""
        k = self.kit
        right, bottom = W - M, H - M
        n, seg, gap = 16, 11, 3
        lit = int(clamp(car.rpm / 8000.0, 0, 1) * n + 0.5)
        x0 = right - n * (seg + gap) + gap
        y = bottom - 12
        lo, hi = LAUNCH_BAND
        for i in range(n):
            r = pygame.Rect(x0 + i * (seg + gap), y, seg, 12)
            band = in_lights and lo <= (i + 0.5) / n * 8000 <= hi
            if i < lit:
                k.slant(r, WHITE, skew=4)
            else:
                k.slant(r, edge=WHITE if band else ((150, 150, 150) if i >= n - 3 else (80, 80, 80)), skew=4)
        electric = car.build.get("engine") == "ELECTRIC"
        gear = "N" if in_lights else ("R" if car.reversing else ("E" if electric else str(car.gear + 1)))
        g = pygame.Rect(0, 0, 40, 40)
        g.bottomright = (right, y - 10)
        k.slant(g, WHITE, skew=8)
        k.text(gear, g.center, "h3", BLACK, anchor="center")
        k.text(self.units, (g.x - 14, g.bottom - 4), "tiny", GREY, anchor="bottomright", spacing=2, shadow=True)
        k.text(str(self.speed_value(car)), (g.x - 62, g.bottom + 6), "num_l", WHITE, anchor="bottomright",
               mono=True, shadow=True)

    # ----------------------------------------------------------- minimap
    def _build_minimap(self, track):
        size = 196
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        pygame.draw.rect(s, (0, 0, 0, 150), s.get_rect(), border_radius=8)
        pygame.draw.rect(s, (80, 80, 80, 255), s.get_rect(), 1, border_radius=8)
        inner = pygame.Rect(16, 16, size - 32, size - 32)
        pts, sc, xf = track_outline(track, inner)
        pts = pts[::2]
        pygame.draw.lines(s, (0, 0, 0, 255), True, pts, 7)
        pygame.draw.lines(s, (175, 175, 175, 255), True, pts, 3)
        sx, sy = pts[0]
        tx, tz = track.tangent[0]
        ax, ay = tz, tx
        for kk in range(-2, 2):
            for j in range(2):
                c = (255, 255, 255, 255) if (kk + j) % 2 == 0 else (0, 0, 0, 255)
                ox = sx + ax * (kk * 3.5 + 1.75) + tx * (j * 3.5 - 1.75)
                oy = sy + ay * (kk * 3.5 + 1.75) - tz * (j * 3.5 - 1.75)
                pygame.draw.rect(s, c, (ox - 1.75, oy - 1.75, 3.5, 3.5))
        self.mm_surf = s
        self.mm_track = track
        self.mm_xf = (sc, xf)

    def minimap(self, race):
        if self.mm_track is not race.track:
            self._build_minimap(race.track)
        s = self.kit.screen
        rect = self.mm_surf.get_rect(topright=(W - M, M))
        s.blit(self.mm_surf, rect)
        sc, (minx, minz, ox, oy) = self.mm_xf

        def mp(x, z):
            return (rect.x + ox + (x - minx) * sc, rect.y + oy - (z - minz) * sc)

        if race.ghost_pose:
            pygame.draw.circle(s, GREY, mp(race.ghost_pose[0], race.ghost_pose[1]), 5, 1)
        order = race.standings()
        for car in reversed(order):
            x, y = mp(car.x, car.z)
            if car.is_player:
                a = car.a
                fx, fy = math.cos(a), -math.sin(a)
                pts = [(x + fx * 9, y + fy * 9), (x - fx * 6 - fy * 6, y - fy * 6 + fx * 6),
                       (x - fx * 3, y - fy * 3), (x - fx * 6 + fy * 6, y - fy * 6 - fx * 6)]
                pygame.draw.polygon(s, (150, 150, 150) if car.human == 1 else WHITE, pts)
                pygame.draw.aalines(s, BLACK, True, pts)
            else:
                pygame.draw.circle(s, (20, 20, 20), (x, y), 5)
                pygame.draw.circle(s, (210, 210, 210), (x, y), 5, 1)

    # ----------------------------------------------------------- panels (cached layers)
    def _layer(self, key, rect, sig, fn, *args):
        """Draw fn(*args) into a cached transparent layer and blit it. The layer is only
        redrawn when `sig` (what the panel shows) changes, so static frames cost one blit."""
        ent = self.layers.get(key)
        size = (rect.right, rect.bottom)
        if ent is None or ent[0] != sig or ent[1].get_size() != size:
            surf = ent[1] if ent is not None and ent[1].get_size() == size else \
                pygame.Surface(size, pygame.SRCALPHA)
            surf.fill((0, 0, 0, 0), rect)
            real = self.kit.screen
            self.kit.screen = surf
            try:
                fn(*args)
            finally:
                self.kit.screen = real
            self.layers[key] = (sig, surf)
            ent = self.layers[key]
        self.kit.screen.blit(ent[1], rect.topleft, rect)

    def position_panel(self, race, dt, car=None):
        p = car or race.player
        order = race.standings()
        pos = order.index(p) + 1
        if self.last_pos is not None and pos != self.last_pos and race.race_time > 1.5:
            self.pos_flash = 0.9
            self.pos_dir = 1 if pos < self.last_pos else -1
        self.last_pos = pos
        self.pos_flash = max(0.0, self.pos_flash - dt)
        flash = self.pos_flash > 0 and (self.pos_flash * 8) % 2 < 1.3
        lap = clamp(p.laps_done + 1, 1, race.laps)
        frac = (p.progress % race.track.n) / race.track.n if p.progress > 0 else 0
        r = pygame.Rect(M, M, 268, 108)
        sig = (pos, len(order), lap, race.laps, flash, self.pos_flash > 0, self.pos_dir, int(frac * 120))
        self._layer("pos", r, sig, self._draw_position, r, pos, len(order), lap, race.laps, flash, frac)

    def _draw_position(self, r, pos, count, lap, laps, flash, frac):
        k = self.kit
        s = k.screen
        if flash:
            pygame.draw.rect(s, WHITE, r, border_radius=6)
        else:
            k.panel(r, alpha=150, border=70)
        fg = BLACK if flash else WHITE
        sub = (60, 60, 60) if flash else GREY
        k.text("POS", (r.x + 18, r.y + 12), "tiny", sub, spacing=4)
        nr = k.text(str(pos), (r.x + 16, r.y + 60), "num_l", fg, anchor="midleft", mono=True)
        k.text(f"/{count}", (nr.right + 4, r.y + 78), "num_s", sub, anchor="bottomleft")
        if self.pos_flash > 0:
            k.triangle((nr.right + 52, r.y + 58), 8, "up" if self.pos_dir > 0 else "down", fg)
        lx = r.x + 150
        k.text("LAP", (lx, r.y + 12), "tiny", sub, spacing=4)
        lr = k.text(f"{lap}", (lx - 2, r.y + 60), "num_l", fg, anchor="midleft", mono=True)
        k.text(f"/{laps}", (lr.right + 4, r.y + 78), "num_s", sub, anchor="bottomleft")
        k.bar((r.x + 14, r.bottom - 12, r.w - 28, 3), frac, fg, (70, 70, 70) if not flash else (190, 190, 190))

    def timing_panel(self, race, y):
        p = race.player
        cur = race.race_time - p.lap_start if p.finish_time is None else None
        rows = (("TIME", fmt(race.race_time), WHITE),
                ("LAP", fmt(cur), (210, 210, 210)),
                ("BEST", fmt(p.best_lap), GREY))
        r = pygame.Rect(M, y, 268, 92)
        # timers refresh at ~30 Hz, which is plenty for reading them
        sig = (int(race.race_time * 30), rows[2][1], cur is None)
        self._layer("timing", r, sig, self._draw_timing, r, rows)

    def _draw_timing(self, r, rows):
        k = self.kit
        k.panel(r, alpha=150, border=70)
        for i, (lab, val, col) in enumerate(rows):
            yy = r.y + 14 + i * 24
            k.text(lab, (r.x + 18, yy + 3), "tiny", GREY, spacing=4)
            k.text(val, (r.right - 18, yy), "num_s", col, anchor="topright", mono=True)

    def tower(self, race, y):
        """Live standings with gaps to the leader."""
        order = race.standings()
        leader = order[0]
        n = race.track.n
        rows = []
        for car in order:
            if car is leader:
                gap = "LEADER" if car.finish_time is None else "FINISH"
            elif car.finish_time is not None:
                gap = f"+{car.finish_time - leader.finish_time:.1f}" if leader.finish_time else "FIN"
            else:
                laps = int((leader.progress - car.progress) // n)
                if laps >= 1:
                    gap = f"+{laps} LAP"
                else:
                    t_ref = leader.split[car.idx] if leader.finish_time is None else leader.finish_time
                    if t_ref <= 0:       # leader never passed this spot (grid): estimate
                        g = (leader.progress - car.progress) * SEG_LEN / max(car.speed, 15.0)
                    else:
                        g = race.race_time - t_ref
                    gap = f"+{max(0.0, g):.1f}"
            rows.append((car.name, gap, car.is_player))
        rows = tuple(rows)
        r = pygame.Rect(M, y, 268, 26 * len(order) + 10)
        # gaps refresh 4x a second (like TV timing graphics); order changes show at once
        order_sig = tuple(n for n, _, _ in rows)
        cached = self.layers.get("tower")
        if cached and cached[0][0] == order_sig and self.t - self.tower_t < 0.25:
            self.kit.screen.blit(cached[1], r.topleft, r)
            return
        self.tower_t = self.t
        self._layer("tower", r, (order_sig, rows), self._draw_tower, r, rows)

    def _draw_tower(self, r, rows):
        k = self.kit
        s = k.screen
        row_h = 26
        k.panel(r, alpha=130, border=0)
        for i, (name, gap, me) in enumerate(rows):
            ry = r.y + 5 + i * row_h
            if me:
                pygame.draw.rect(s, WHITE, (r.x, ry, r.w, row_h))
            fg = BLACK if me else (225, 225, 225)
            box = pygame.Rect(r.x + 8, ry + 3, 22, row_h - 6)
            pygame.draw.rect(s, BLACK if me else (225, 225, 225), box, border_radius=3)
            k.text(str(i + 1), box.center, "tiny", WHITE if me else BLACK, anchor="center")
            k.text(name, (r.x + 42, ry + row_h / 2), "label", fg, anchor="midleft", spacing=2)
            k.text(gap, (r.right - 12, ry + row_h / 2), "label", fg if me else GREY, anchor="midright",
                   mono=True)

    def trial_panel(self, race):
        if race.done_t is not None:
            cur = race.last_run            # frozen at the line
        else:
            cur = race.race_time if race.state == "race" else 0.0
        d = None if race.delta is None else round(race.delta, 2)
        r = pygame.Rect(M, M, 300, 236)
        sig = (race.run, int(cur * 30), race.last_run, race.record_time, d)
        self._layer("trial", r, sig, self._draw_trial, race, cur, d)

    def _draw_trial(self, race, cur, d):
        k = self.kit
        r = pygame.Rect(M, M, 300, 172)
        k.panel(r, alpha=150, border=70)
        k.text("TIME TRIAL", (r.x + 18, r.y + 12), "tiny", GREY, spacing=4)
        k.text(f"RUN {race.run}", (r.right - 18, r.y + 12), "tiny", GREY, anchor="topright", spacing=4)
        k.text(fmt(cur), (r.x + 16, r.y + 26), "num_l", WHITE, mono=True)
        k.text("LAST", (r.x + 18, r.y + 106), "tiny", GREY, spacing=4)
        k.text(fmt(race.last_run), (r.right - 18, r.y + 102), "num_s", (210, 210, 210), anchor="topright", mono=True)
        k.text("BEST", (r.x + 18, r.y + 134), "tiny", GREY, spacing=4)
        k.text(fmt(race.record_time), (r.right - 18, r.y + 130), "num_s", WHITE, anchor="topright", mono=True)
        if d is not None:
            box = pygame.Rect(M, r.bottom + 10, 150, 44)
            faster = d < 0
            if faster:
                pygame.draw.rect(k.screen, WHITE, box, border_radius=6)
            else:
                k.panel(box, alpha=170, border=120)
            k.text(f"{'-' if faster else '+'}{abs(d):.2f}", box.center, "num_m",
                   BLACK if faster else WHITE, anchor="center", mono=True)
            k.text("VS GHOST", (box.right + 12, box.centery), "tiny", GREY, anchor="midleft", spacing=3)

    # ----------------------------------------------------------- centre messages
    def banners_draw(self, dt):
        k = self.kit
        keep = []
        for b in self.banners:
            text, sub, t, dur, big = b
            b[2] += dt
            if b[2] > dur:
                continue
            keep.append(b)
            a_in = ease_out(b[2] / 0.25)
            a_out = clamp((dur - b[2]) / 0.3, 0, 1)
            alpha = int(255 * a_in * a_out)
            y = H * 0.27 if big else 120
            y += (1 - a_in) * -24
            font = "h1" if big else "h3"
            r = k.text(text, (W / 2, y), font, WHITE, anchor="center", spacing=8 if big else 4,
                       shadow=True, alpha=alpha)
            if sub:
                k.text(sub, (W / 2, r.bottom + 6), "num_s" if any(ch.isdigit() for ch in sub) else "label",
                       (220, 220, 220), anchor="midtop", mono=True, shadow=True, alpha=alpha)
        self.banners = keep

    def wrong_way(self, race, car=None):
        if (car or race.player).wrong_way <= 1.0:
            return
        k = self.kit
        if (self.t * 3) % 1 < 0.65:
            r = pygame.Rect(0, 0, 440, 66)
            r.center = (W / 2, H * 0.3)
            k.slant(r, WHITE)
            k.stripes(r)
            k.text("WRONG WAY", (r.centerx + 8, r.centery), "h3", BLACK, anchor="center", spacing=8)
        # "PRESS [R / Y] TO RESET" with the right glyph for the active device
        word = "RETRY" if race.mode == "trial" else "RESET"
        lw = k.size("PRESS", "tiny", spacing=4)[0]
        tw = k.size("TO " + word, "tiny", spacing=4)[0]
        gw = k.prompt_width("reset")
        x = W / 2 - (lw + gw + tw + 20) / 2
        y = H * 0.3 + 42
        k.text("PRESS", (x, y + 14), "tiny", WHITE, anchor="midleft", spacing=4, shadow=True)
        end = k.prompt("reset", x + lw + 10, y)
        k.text("TO " + word, (end + 10, y + 14), "tiny", WHITE, anchor="midleft", spacing=4, shadow=True)

    def start_lights(self, reds, green, lights_t, top=20):
        k = self.kit
        s = k.screen
        r, gap = 20, 58
        box = pygame.Rect(0, 0, gap * 3 + 16, r * 2 + 26)
        box.midtop = (W // 2, top)
        pygame.draw.rect(s, (0, 0, 0), box, border_radius=12)
        pygame.draw.rect(s, (170, 170, 170), box, 2, border_radius=12)
        for i in range(3):
            c = (box.left + 8 + gap // 2 + gap * i, box.centery)
            col = (GREEN if i == 2 else None) if green else (RED if i < min(reds, 2) else None)
            if col:
                pygame.draw.circle(s, blend(col, (0, 0, 0), 0.7), c, r + 7)
                pygame.draw.circle(s, col, c, r)
                pygame.draw.circle(s, blend(col, (255, 255, 255), 0.6), (c[0] - 6, c[1] - 6), 5)
            else:
                pygame.draw.circle(s, (26, 26, 26), c, r)
            pygame.draw.circle(s, (110, 110, 110), c, r, 1)
        if not green:
            k.text("GET READY", (W / 2, box.bottom + 14), "label", WHITE, anchor="midtop", spacing=8,
                   shadow=True)
            k.text("HOLD THE REVS IN THE BAND FOR A PERFECT START", (W / 2, box.bottom + 40), "tiny",
                   (200, 200, 200), anchor="midtop", spacing=3, shadow=True)

    def controls_hint(self, race):
        if race.race_time > 7 or race.state == "lights" or race.run > 1:
            return
        a = clamp((7 - race.race_time) / 1.5, 0, 1)
        if a <= 0:
            return
        k = self.kit
        y = H - 52
        x = M
        r_text = "RETRY" if race.mode == "trial" else "RESET"
        for action, text in (("drift", "DRIFT"), ("reset", r_text), ("camera", "CAMERA"), ("pause", "PAUSE")):
            end = k.prompt(action, x, y)
            k.text(text, (end + 8, y + 14), "tiny", GREY, anchor="midleft", spacing=3,
                   alpha=int(255 * a))
            x = end + 8 + k.size(text, "tiny", spacing=3)[0] + 24

    # ----------------------------------------------------------- main
    def slipstream(self, car, center=None):
        """A chip above the rev counter while you're in someone's slipstream."""
        if car.draft < 0.2:
            return
        k = self.kit
        r = pygame.Rect(0, 0, 150, 26)
        r.center = center or (W - M - self.GR - 10, H - M - 2 * self.GR - 46)
        fill = int(120 + 135 * min(1.0, (car.draft - 0.2) / 0.5))
        k.slant(r, (fill, fill, fill), skew=8)
        k.text("SLIPSTREAM", (r.centerx + 2, r.centery), "tiny", BLACK, anchor="center", spacing=4)

    def draw_split(self, race, car, size, dt):
        """One player's half of a split screen: position, rev counter, slipstream, banners.
        Positions follow the viewport (W/H are swapped to its size while drawing)."""
        global W, H
        saved = (W, H)
        W, H = size
        try:
            self.t += dt
            self.position_panel(race, dt, car)
            chip = pygame.Rect(M + 280, M, 58, 30)
            self.kit.slant(chip, WHITE if car.human == 0 else (150, 150, 150), skew=8)
            self.kit.text(car.name, (chip.centerx + 2, chip.centery), "label", BLACK, anchor="center", spacing=2)
            if H < 500:                         # top / bottom: compact speedo
                self.speedo_compact(car, race.state == "lights")
                self.slipstream(car, (W - M - 150, H - M - 92))
            else:
                self.gauge(car, race.state == "lights")
                self.slipstream(car)
            self.wrong_way(race, car)
            self.banners_draw(dt)
        finally:
            W, H = saved

    def speed_value(self, car):
        return int(car.speed * (1.864 if self.units == "MPH" else 3.0))

    def draw(self, race, show_minimap, dt, clean=False):
        self.t += dt
        p = race.player
        if race.mode == "trial":
            self.trial_panel(race)
        else:
            self.position_panel(race, dt)
            if not clean:
                self.timing_panel(race, M + 118)
                self.tower(race, M + 220)
                self.lap_delta(race, p)
                self.gaps(race, p)
        self.gauge(p, race.state == "lights")
        self.slipstream(p)
        if show_minimap and not clean:
            self.minimap(race)
        lights = race.lights()
        if lights:
            self.start_lights(*lights, race.lights_t)
        self.intro_card(race)
        self.wrong_way(race)
        self.banners_draw(dt)
        self.finish_card(dt)
        if not clean:
            self.controls_hint(race)

    # ----------------------------------------------------------- free roam
    def distance_text(self, metres):
        if self.units == "MPH":
            return f"{metres / 1609.34:.2f}", "MI"
        return f"{metres / 1000:.2f}", "KM"

    def draw_cruise(self, cruise, p, dt, clean=False, best=0.0):
        self.t += dt
        run = cruise.run_of(p)
        self.cruise_panel(run, best, clean)
        self.gauge(p, False)
        self.slipstream(p)
        self.region_card(cruise, p)
        self.cruise_wrong_way(p)
        self.banners_draw(dt)
        if not clean and cruise.time < 9:
            self.cruise_hint(cruise.time)

    def cruise_panel(self, run, best, clean=False):
        val, unit = self.distance_text(run.distance)
        rec = run.distance > best and best > 0
        bv, bu = self.distance_text(max(best, run.distance))
        m, sec = divmod(int(run.time), 60)
        r = pygame.Rect(M, M, 300, 72 if clean else 128)
        sig = (val, unit, rec, bv, m, sec, clean)
        self._layer("cruise", r, sig, self._draw_cruise_panel, r, val, unit, rec, bv, bu, m, sec, clean)

    def _draw_cruise_panel(self, r, val, unit, rec, bv, bu, m, sec, clean):
        k = self.kit
        k.panel(r, alpha=150, border=70)
        k.text("DISTANCE", (r.x + 18, r.y + 12), "tiny", GREY, spacing=4)
        vr = k.text(val, (r.x + 16, r.y + 30), "num_l", WHITE, mono=True)
        k.text(unit, (vr.right + 8, vr.bottom - 8), "label", GREY, anchor="bottomleft", spacing=3)
        if rec:
            chip = pygame.Rect(r.right - 92, r.y + 10, 76, 20)
            k.slant(chip, WHITE, skew=6)
            k.text("NEW BEST", chip.center, "tiny", BLACK, anchor="center", spacing=2)
        if clean:
            return
        y = r.y + 100
        pygame.draw.line(k.screen, (70, 70, 70), (r.x + 16, y - 10), (r.right - 16, y - 10))
        k.text("BEST", (r.x + 18, y), "tiny", GREY, spacing=4)
        k.text(f"{bv} {bu}", (r.x + 62, y - 3), "label", (210, 210, 210), mono=True)
        k.text("TIME", (r.x + 170, y), "tiny", GREY, spacing=4)
        k.text(f"{m}:{sec:02d}", (r.right - 18, y - 3), "label", (210, 210, 210), anchor="topright", mono=True)

    def region_card(self, cruise, p, bottom=None):
        """Entering a new part of the country: a lower third, like the race intro."""
        reg = cruise.region(p)
        if not reg:
            return
        name, t = reg
        a = ease_out(t / 0.45) * clamp((4.0 - t) / 0.5, 0, 1)
        if a <= 0:
            return
        k = self.kit
        tw = max(k.size(name, "h3", spacing=4)[0], k.size("NOW ENTERING", "tiny", spacing=3)[0]) + 90
        r = pygame.Rect(0, 0, tw, 70)
        r.bottomleft = (M - (1 - a) * (tw + 40), bottom or (H - M - 40))
        k.slant(r, WHITE, skew=16)
        k.stripes(r, skew=8, count=3)
        k.text("NOW ENTERING", (r.x + 62, r.y + 20), "tiny", (70, 70, 70), anchor="midleft", spacing=3)
        k.text(name, (r.x + 60, r.y + 45), "h3", BLACK, anchor="midleft", spacing=4)

    def cruise_wrong_way(self, p):
        if p.wrong_way <= 1.5 or (self.t * 3) % 1 > 0.65:
            return
        k = self.kit
        r = pygame.Rect(0, 0, 440, 66)
        r.center = (W / 2, H * 0.3)
        k.slant(r, WHITE)
        k.stripes(r)
        k.text("WRONG WAY", (r.centerx + 8, r.centery), "h3", BLACK, anchor="center", spacing=8)

    def cruise_hint(self, t):
        a = clamp((9 - t) / 1.5, 0, 1)
        k = self.kit
        y = H - 52
        x = M
        for action, text in (("drift", "DRIFT"), ("reset", "BACK ON THE ROAD"), ("camera", "CAMERA"),
                             ("pause", "PAUSE")):
            end = k.prompt(action, x, y)
            k.text(text, (end + 8, y + 14), "tiny", GREY, anchor="midleft", spacing=3, alpha=int(255 * a))
            x = end + 8 + k.size(text, "tiny", spacing=3)[0] + 24
        k.text("DON'T HIT ANYTHING. HOW FAR CAN YOU GO?", (W / 2, H * 0.2), "label", WHITE, anchor="center",
               spacing=5, shadow=True, alpha=int(255 * a * clamp((t - 0.3) / 0.5, 0, 1)))

    def draw_cruise_split(self, cruise, car, size, dt):
        global W, H
        saved = (W, H)
        W, H = size
        try:
            self.t += dt
            run = cruise.run_of(car)
            val, unit = self.distance_text(run.distance)
            r = pygame.Rect(M, M, 210, 62)
            self._layer("cruise_s", r, (val, unit), self._draw_split_distance, r, val, unit)
            chip = pygame.Rect(r.right + 12, M, 58, 30)
            self.kit.slant(chip, WHITE if car.human == 0 else (150, 150, 150), skew=8)
            self.kit.text(car.name, (chip.centerx + 2, chip.centery), "label", BLACK, anchor="center", spacing=2)
            if H < 500:
                self.speedo_compact(car, False)
            else:
                self.gauge(car, False)
            self.region_card(cruise, car, bottom=H - M - 20 if H < 500 else None)
            self.cruise_wrong_way(car)
            self.banners_draw(dt)
        finally:
            W, H = saved

    def _draw_split_distance(self, r, val, unit):
        k = self.kit
        k.panel(r, alpha=150, border=70)
        k.text("DISTANCE", (r.x + 16, r.y + 10), "tiny", GREY, spacing=4)
        vr = k.text(val, (r.x + 14, r.y + 24), "num_m", WHITE, mono=True)
        k.text(unit, (vr.right + 6, vr.bottom - 6), "tiny", GREY, anchor="bottomleft", spacing=3)

    # ----------------------------------------------------------- race info
    def lap_delta(self, race, p):
        """Live delta to your best lap, from lap two on."""
        if p.best_rel is None or p.finish_time is not None or race.state != "race":
            return
        into = race.race_time - p.lap_start
        if into < 1.5:
            return
        d = into - p.best_rel[p.idx]
        if abs(d) > 30:
            return
        k = self.kit
        r = pygame.Rect(M + 280, M + 118, 132, 40)
        ahead = d < 0
        k.slant(r, WHITE if ahead else (0, 0, 0), alpha=255 if ahead else 160, skew=10)
        if not ahead:
            k.slant(r, edge=(90, 90, 90), skew=10)
        col = BLACK if ahead else WHITE
        k.text("VS BEST", (r.x + 22, r.y + 11), "tiny", (80, 80, 80) if ahead else GREY, anchor="midleft", spacing=3)
        k.text(f"{d:+.2f}", (r.right - 16, r.y + 27), "num_s", col, anchor="midright", mono=True)

    def gaps(self, race, p):
        """Interval to the car ahead and behind, refreshed a few times a second."""
        order = race.standings()
        if len(order) < 2 or p.finish_time is not None or race.state != "race" or race.race_time < 3:
            return
        i = order.index(p)
        rows = []
        if i > 0:
            a = order[i - 1]
            t = a.split[p.idx]
            gap = race.race_time - t if t > 0 and a.progress - p.progress < race.track.n else None
            rows.append(("AHEAD", a.name, gap))
        if i < len(order) - 1:
            b = order[i + 1]
            t = p.split[b.idx]
            gap = race.race_time - t if t > 0 and p.progress - b.progress < race.track.n else None
            rows.append(("BEHIND", b.name, gap))
        sig = tuple((lab, n, None if g is None else round(g, 1)) for lab, n, g in rows)
        r = pygame.Rect(M, H - M - 92, 268, 30 * len(rows) + 10)
        self._layer("gaps", pygame.Rect(M, H - M - 92, 268, 70), sig, self._draw_gaps, r, rows)

    def _draw_gaps(self, r, rows):
        k = self.kit
        for j, (lab, name, gap) in enumerate(rows):
            row = pygame.Rect(r.x, r.y + j * 32, 268, 28)
            k.slant(row, (0, 0, 0), alpha=150, skew=8)
            k.text(lab, (row.x + 16, row.centery), "tiny", GREY, anchor="midleft", spacing=3)
            k.text(name, (row.x + 86, row.centery), "label", WHITE, anchor="midleft", spacing=2)
            k.text("--" if gap is None else f"{gap:.1f}", (row.right - 16, row.centery), "label", WHITE,
                   anchor="midright", mono=True)

    def intro_card(self, race):
        """TV lower third while the lights run: the event, the track, the conditions."""
        if not self.intro or race.demo:
            return
        if race.state == "intro":
            return                          # the intro overlay shows it full size
        t = race.lights_t if race.state == "lights" else race.marks[2] + race.race_time
        a = clamp((race.marks[2] + 0.8 - t) / 0.4, 0, 1) * (1.0 if race.intro_t > 0 else ease_out(t / 0.5))
        if a <= 0:
            return
        k = self.kit
        title, sub = self.intro
        tw = max(k.size(title, "h3", spacing=4)[0], k.size(sub, "tiny", spacing=3)[0]) + 90
        r = pygame.Rect(0, 0, tw, 70)
        r.bottomleft = (M - (1 - a) * (tw + 40), H - M - 120)
        k.slant(r, WHITE, skew=16)
        k.stripes(r, skew=8, count=3)
        k.text(title, (r.x + 60, r.y + 26), "h3", BLACK, anchor="midleft", spacing=4)
        k.text(sub, (r.x + 62, r.y + 53), "tiny", (70, 70, 70), anchor="midleft", spacing=3)

    def finish_card(self, dt):
        """Taking the flag: a chequered band and your position, before the results."""
        if not self.finish:
            return
        label, t = self.finish
        t += dt
        self.finish = (label, t)
        a = ease_out(t / 0.35) * clamp((1.6 - t) / 0.3, 0, 1)
        if a <= 0:
            return
        k = self.kit
        s = k.screen
        y = int(H * 0.3)
        sq = 18
        shift = int(t * 220) % (sq * 2)
        band_w = int(W * a)
        x0 = (W - band_w) // 2
        for row in range(2):
            yy = y - 70 if row == 0 else y + 60
            for i in range(-2, band_w // sq + 2):
                x = x0 + i * sq - shift
                if x + sq < x0 or x > x0 + band_w:
                    continue
                col = WHITE if (i + row) % 2 == 0 else BLACK
                pygame.draw.rect(s, col, (max(x, x0), yy, min(sq, x0 + band_w - max(x, x0)), sq))
        k.text("FINISH", (W / 2, y - 6), "h1", WHITE, anchor="center", spacing=14, shadow=True,
               alpha=int(255 * a))
        k.text(label, (W / 2, y + 36), "label", (220, 220, 220), anchor="center", spacing=6,
               shadow=True, alpha=int(255 * a))
