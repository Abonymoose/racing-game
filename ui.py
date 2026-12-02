"""UI toolkit (fonts, text, slanted buttons, input prompts, blur) and the menu screens.

Visual language: motorsport-graphics parallelograms. Selected = solid white with black
text and black "speed stripes"; idle = dark translucent with a thin edge. Input prompts
switch between keyboard keys and controller glyphs (Xbox, PlayStation or Nintendo) depending on the last device used.

Type is Saira Condensed (SIL Open Font License, see fonts/OFL.txt), bundled in fonts/.
"""
import math
import random
from pathlib import Path

import pygame

import garage as G
from config import BLACK, GREY, H, THEMES, W, WHITE, SEG_LEN, clamp, fmt

FONT_DIR = Path(__file__).parent / "fonts"
FONT_FILES = {True: "SairaCondensed-Bold.ttf", False: "SairaCondensed-Medium.ttf"}
SYSTEM_FONTS = ("bahnschrift", "segoeui", "arial")      # only if fonts/ is missing


def _font(size, bold=False):
    """Returns (font, crop). crop = (top, height) trims Saira's tall line box to a box with
    the capitals centred in it, so all-caps labels sit in the middle of buttons."""
    path = FONT_DIR / FONT_FILES[bold]
    if path.exists():
        try:
            f = pygame.font.Font(str(path), size)
            top = max(0, f.get_ascent() - round(size * 0.86))
            return f, (top, min(f.get_height() - top, round(size * 1.02)))
        except (pygame.error, OSError):
            pass
    for name in SYSTEM_FONTS:
        path = pygame.font.match_font(name, bold=bold)
        if path:
            f = pygame.font.Font(path, size)
            if bold and "bahnschrift" in path:
                f.set_bold(True)
            return f, None
    return pygame.font.SysFont(None, size, bold=bold), None


def ease_out(t):
    t = clamp(t, 0.0, 1.0)
    return 1 - (1 - t) ** 3


SKEW = 0.4            # parallelogram lean as a fraction of height

# input prompts per action: keyboard keys vs controller glyphs (Xbox names here; PlayStation
# and Nintendo pads get their own names and symbols when drawn)
SHOULDERS = {"ps": {"LB": "L1", "RB": "R1", "LT": "L2", "RT": "R2"},
             "nintendo": {"LB": "L", "RB": "R", "LT": "ZL", "RT": "ZR"}}
NINTENDO_FACE = {"A": "B", "B": "A", "X": "Y", "Y": "X"}      # same positions, swapped letters
KB_PROMPTS = {
    "nav": [("key", "up"), ("key", "down")],
    "change": [("key", "left"), ("key", "right")],
    "hsel": [("key", "left"), ("key", "right")],
    "confirm": [("key", "ENTER")],
    "back": [("key", "ESC")],
    "pause": [("key", "ESC")],
    "reset": [("key", "R")],
    "drift": [("key", "SPACE")],
    "camera": [("key", "C")],
    "look": [("key", "Q")],
    "throttle": [("key", "up"), ("key", "W")],
    "brake": [("key", "down"), ("key", "S")],
    "steer": [("key", "left"), ("key", "right")],
    "zoom": [("key", "Q"), ("key", "E")],
    "hide": [("key", "H")],
}
PAD_PROMPTS = {
    "nav": [("dpad", "v")],
    "change": [("dpad", "h")],
    "hsel": [("dpad", "h")],
    "confirm": [("face", "A")],
    "back": [("face", "B")],
    "pause": [("menu", None)],
    "reset": [("face", "Y")],
    "drift": [("face", "A")],
    "camera": [("face", "X")],
    "look": [("shoulder", "LB")],
    "throttle": [("shoulder", "RT")],
    "brake": [("shoulder", "LT")],
    "steer": [("stick", "L")],
    "zoompad": [("shoulder", "LT"), ("shoulder", "RT")],
    "hide": [("face", "Y")],
}


class Kit:
    """Shared drawing helpers. All text is cached as surfaces."""

    def __init__(self, screen):
        self.screen = screen
        specs = {
            "logo": (128, True), "h1": (88, True), "h2": (54, True), "menu": (46, True),
            "h3": (34, True), "card": (30, True), "body": (25, True), "label": (18, True),
            "small": (16, False), "tiny": (14, True),
            "num_xl": (100, True), "num_l": (62, True), "num_m": (38, True),
            "num_s": (25, True),
        }
        self.f, self.crop = {}, {}
        for name, (size, bold) in specs.items():
            self.f[name], self.crop[name] = _font(size, bold)
        self.cache = {}
        self.panels = {}
        self.slants = {}
        self.shade = pygame.Surface((W, H), pygame.SRCALPHA)
        self.shade_a = -1
        self.dim_surf = pygame.Surface((W, H))
        self.device = "kb"        # "kb" or "pad": which prompts to show
        self.family = "xbox"      # which pad: "xbox", "ps" or "nintendo"
        self.kb_override = {}     # action -> keyboard glyphs from the player's bindings

    # ----------------------------------------------------------- text
    def _render(self, txt, font, color, spacing, mono):
        surf = self._render_line(txt, font, color, spacing, mono)
        crop = self.crop[font]
        if crop:
            top, h = crop
            surf = surf.subsurface((0, top, surf.get_width(), min(h, surf.get_height() - top))).copy()
        return surf

    def _render_line(self, txt, font, color, spacing, mono):
        f = self.f[font]
        if not spacing and not mono:
            return f.render(txt, True, color)
        if mono:
            cell = max(f.size(d)[0] for d in "0123456789")
            widths = [cell if ch.isdigit() else f.size(ch)[0] for ch in txt]
        else:
            widths = [f.size(ch)[0] for ch in txt]
        total = sum(widths) + spacing * max(0, len(txt) - 1)
        surf = pygame.Surface((max(1, total), f.get_height()), pygame.SRCALPHA)
        x = 0
        for ch, w in zip(txt, widths):
            g = f.render(ch, True, color)
            surf.blit(g, (x + (w - g.get_width()) // 2, 0))
            x += w + spacing
        return surf

    def text_surf(self, txt, font="body", color=WHITE, spacing=0, mono=False, shadow=False):
        key = (txt, font, color, spacing, mono, shadow)
        img = self.cache.get(key)
        if img is None:
            if len(self.cache) > 900:
                self.cache.clear()
            fg = self._render(txt, font, color, spacing, mono)
            if shadow:
                img = pygame.Surface((fg.get_width() + 2, fg.get_height() + 2), pygame.SRCALPHA)
                sh = self._render(txt, font, BLACK, spacing, mono)
                img.blit(sh, (2, 2))
                img.blit(fg, (0, 0))
            else:
                img = fg
            self.cache[key] = img
        return img

    def text(self, txt, pos, font="body", color=WHITE, anchor="topleft", spacing=0,
             mono=False, shadow=False, alpha=255):
        img = self.text_surf(txt, font, color, spacing, mono, shadow)
        rect = img.get_rect(**{anchor: pos})
        if alpha < 255:
            img.set_alpha(alpha)
            self.screen.blit(img, rect)
            img.set_alpha(255)
        else:
            self.screen.blit(img, rect)
        return rect

    def size(self, txt, font="body", spacing=0, mono=False):
        return self.text_surf(txt, font, WHITE, spacing, mono).get_size()

    # ----------------------------------------------------------- shapes
    def panel(self, rect, alpha=150, border=60, radius=6):
        rect = pygame.Rect(rect)
        key = (rect.w, rect.h, alpha, border, radius)
        surf = self.panels.get(key)
        if surf is None:
            surf = pygame.Surface((rect.w, rect.h), pygame.SRCALPHA)
            pygame.draw.rect(surf, (0, 0, 0, alpha), surf.get_rect(), border_radius=radius)
            if border:
                pygame.draw.rect(surf, (border, border, border, 255), surf.get_rect(), 1, border_radius=radius)
            self.panels[key] = surf
        self.screen.blit(surf, rect)
        return rect

    @staticmethod
    def slant_pts(rect, skew=None):
        r = pygame.Rect(rect)
        sk = r.h * SKEW if skew is None else skew
        return [(r.x + sk, r.y), (r.right, r.y), (r.right - sk, r.bottom), (r.x, r.bottom)]

    def slant(self, rect, fill=None, edge=None, alpha=255, skew=None):
        """Parallelogram leaning right. Translucent fills are cached per size."""
        r = pygame.Rect(rect)
        pts = self.slant_pts(r, skew)
        if fill is not None:
            if alpha >= 255:
                pygame.draw.polygon(self.screen, fill, pts)
            else:
                key = (r.w, r.h, fill, alpha, skew)
                surf = self.slants.get(key)
                if surf is None:
                    surf = pygame.Surface((r.w + 1, r.h + 1), pygame.SRCALPHA)
                    pygame.draw.polygon(surf, (*fill, alpha), [(x - r.x, y - r.y) for x, y in pts])
                    self.slants[key] = surf
                self.screen.blit(surf, r.topleft)
        if edge is not None:
            pygame.draw.aalines(self.screen, edge, True, pts)
        return pts

    def stripes(self, rect, color=BLACK, count=2, skew=None):
        """Black 'speed stripes' at the leading edge of a selected slant."""
        r = pygame.Rect(rect)
        sk = r.h * SKEW if skew is None else skew
        for i in range(count):
            x = r.x + sk * 0.55 + 6 + i * 8
            # leaning with the button
            pts = [(x + sk * 0.5, r.y + 5), (x + sk * 0.5 + 4, r.y + 5), (x + 4, r.bottom - 5), (x, r.bottom - 5)]
            pygame.draw.polygon(self.screen, color, pts)

    def button(self, rect, label, selected, font="body", spacing=4):
        r = pygame.Rect(rect)
        if selected:
            self.slant(r, WHITE)
            self.stripes(r)
            self.text(label, (r.centerx + 12, r.centery), font, BLACK, anchor="center", spacing=spacing)
        else:
            self.slant(r, (0, 0, 0), alpha=160)
            self.slant(r, edge=(110, 110, 110))
            self.text(label, r.center, font, (205, 205, 205), anchor="center", spacing=spacing)
        return r

    def darken(self, alpha):
        a = int(alpha)
        if a <= 0:
            return
        if a != self.shade_a:              # refill only when the level changes
            self.shade.fill((0, 0, 0, a))
            self.shade_a = a
        self.screen.blit(self.shade, (0, 0))

    def dim(self, level):
        """Multiply the whole screen by level (0..255)."""
        self.dim_surf.fill((level, level, level))
        self.screen.blit(self.dim_surf, (0, 0), special_flags=pygame.BLEND_MULT)

    def blur_screen(self, factor=8):
        small = pygame.transform.smoothscale(self.screen, (W // factor, H // factor))
        self.screen.blit(pygame.transform.smoothscale(small, (W, H)), (0, 0))

    def triangle(self, center, size, direction, color):
        cx, cy = center
        if direction == "left":
            pts = [(cx - size, cy), (cx + size * 0.6, cy - size), (cx + size * 0.6, cy + size)]
        elif direction == "right":
            pts = [(cx + size, cy), (cx - size * 0.6, cy - size), (cx - size * 0.6, cy + size)]
        elif direction == "up":
            pts = [(cx, cy - size), (cx - size, cy + size * 0.6), (cx + size, cy + size * 0.6)]
        else:
            pts = [(cx, cy + size), (cx - size, cy - size * 0.6), (cx + size, cy - size * 0.6)]
        pygame.draw.polygon(self.screen, color, pts)

    def bar(self, rect, frac, fg=WHITE, bg=(60, 60, 60)):
        r = pygame.Rect(rect)
        pygame.draw.rect(self.screen, bg, r)
        if frac > 0:
            pygame.draw.rect(self.screen, fg, (r.x, r.y, int(r.w * clamp(frac, 0, 1)), r.h))

    # ----------------------------------------------------------- input glyphs
    def glyph_width(self, kind, arg):
        if kind == "key":
            if arg in ("up", "down", "left", "right"):
                return 34
            return max(34, self.size(arg, "tiny")[0] + 22)
        if kind == "shoulder":
            return 38
        if kind == "dpad":
            return 28
        return 28                         # face / stick / menu: circles

    def glyph(self, kind, arg, x, y, alpha=255):
        """Draw one prompt glyph with its top-left at (x, y), 28 px tall. Returns width."""
        s = self.screen
        w = self.glyph_width(kind, arg)
        cy = y + 14
        if kind == "key":
            r = pygame.Rect(x, y, w, 28)
            self.slant(r, (44, 44, 44), skew=7)
            self.slant(r, edge=(175, 175, 175), skew=7)
            if arg in ("up", "down", "left", "right"):
                self.triangle((r.centerx, cy), 6, arg, WHITE)
            else:
                self.text(arg, (r.centerx, cy), "tiny", WHITE, anchor="center")
        elif kind == "face":
            c = (x + 14, cy)
            pygame.draw.circle(s, (30, 30, 30), c, 13)
            pygame.draw.circle(s, WHITE, c, 13, 2)
            if self.family == "ps":                  # cross, circle, square, triangle
                cx_, cy_ = c
                if arg == "A":
                    pygame.draw.line(s, WHITE, (cx_ - 5, cy_ - 5), (cx_ + 5, cy_ + 5), 2)
                    pygame.draw.line(s, WHITE, (cx_ - 5, cy_ + 5), (cx_ + 5, cy_ - 5), 2)
                elif arg == "B":
                    pygame.draw.circle(s, WHITE, c, 6, 2)
                elif arg == "X":
                    pygame.draw.rect(s, WHITE, (cx_ - 5, cy_ - 5, 11, 11), 2)
                else:
                    pygame.draw.polygon(s, WHITE, [(cx_, cy_ - 6), (cx_ - 6, cy_ + 5), (cx_ + 6, cy_ + 5)], 2)
            else:
                lab = NINTENDO_FACE.get(arg, arg) if self.family == "nintendo" else arg
                self.text(lab, c, "label", WHITE, anchor="center")
        elif kind == "shoulder":
            r = pygame.Rect(x, y + 2, w, 24)
            pygame.draw.rect(s, (30, 30, 30), r, border_top_left_radius=10, border_top_right_radius=10,
                             border_bottom_left_radius=4, border_bottom_right_radius=4)
            pygame.draw.rect(s, WHITE, r, 2, border_top_left_radius=10, border_top_right_radius=10,
                             border_bottom_left_radius=4, border_bottom_right_radius=4)
            self.text(SHOULDERS.get(self.family, {}).get(arg, arg), r.center, "tiny", WHITE, anchor="center")
        elif kind == "dpad":
            cx = x + 14
            arm = 9
            for horiz in (True, False):
                rr = pygame.Rect(0, 0, arm * 2 + 8, 8) if horiz else pygame.Rect(0, 0, 8, arm * 2 + 8)
                rr.center = (cx, cy)
                pygame.draw.rect(s, (40, 40, 40), rr, border_radius=2)
            hl = [(-1, 0), (1, 0)] if arg == "h" else [(0, -1), (0, 1)]
            for dx, dy in hl:
                rr = pygame.Rect(0, 0, 8, 8)
                rr.center = (cx + dx * (arm + 0), cy + dy * (arm + 0))
                pygame.draw.rect(s, WHITE, rr, border_radius=2)
            for horiz in (True, False):
                rr = pygame.Rect(0, 0, arm * 2 + 8, 8) if horiz else pygame.Rect(0, 0, 8, arm * 2 + 8)
                rr.center = (cx, cy)
                pygame.draw.rect(s, (175, 175, 175), rr, 1, border_radius=2)
        elif kind == "stick":
            c = (x + 14, cy)
            pygame.draw.circle(s, (30, 30, 30), c, 13)
            pygame.draw.circle(s, WHITE, c, 13, 2)
            pygame.draw.circle(s, (175, 175, 175), c, 7)
            self.text(arg, c, "tiny", BLACK, anchor="center")
        elif kind == "menu":
            c = (x + 14, cy)
            pygame.draw.circle(s, (30, 30, 30), c, 13)
            pygame.draw.circle(s, WHITE, c, 13, 2)
            if self.family == "nintendo":              # the + button
                pygame.draw.line(s, WHITE, (c[0] - 5, c[1]), (c[0] + 5, c[1]), 2)
                pygame.draw.line(s, WHITE, (c[0], c[1] - 5), (c[0], c[1] + 5), 2)
            else:                                        # Xbox menu / PlayStation options: three lines
                for dy in (-4, 0, 4):
                    pygame.draw.line(s, WHITE, (c[0] - 5, c[1] + dy), (c[0] + 5, c[1] + dy), 2)
        return w

    def prompt_list(self, action, device=None):
        if (device or self.device) == "pad":
            return PAD_PROMPTS[action]
        return self.kb_override.get(action) or KB_PROMPTS[action]

    def prompt_width(self, action, device=None):
        g = self.prompt_list(action, device)
        return sum(self.glyph_width(k, a) for k, a in g) + 5 * (len(g) - 1)

    def prompt(self, action, x, y, device=None):
        """Draw the glyph(s) for an action; returns the x after them."""
        for kind, arg in self.prompt_list(action, device):
            x += self.glyph(kind, arg, x, y) + 5
        return x - 5

    def hints(self, items, center_x, y):
        """Footer hint bar. items: list of (action, label)."""
        parts = []
        for action, label in items:
            lw = self.size(label, "tiny", spacing=2)[0]
            parts.append((action, label, self.prompt_width(action) + 10 + lw))
        total = sum(p[2] for p in parts) + 34 * (len(parts) - 1)
        x = center_x - total / 2
        for action, label, width in parts:
            end = self.prompt(action, x, y)
            self.text(label, (end + 10, y + 14), "tiny", GREY, anchor="midleft", spacing=2)
            x += width + 34


# ---------------------------------------------------------------- track preview
def track_outline(track, rect):
    """Scale the centre line into rect (keeping aspect); returns screen points."""
    xs = [p[0] for p in track.center]
    zs = [p[1] for p in track.center]
    minx, maxx, minz, maxz = min(xs), max(xs), min(zs), max(zs)
    span = max(maxx - minx, maxz - minz)
    sc = min(rect.w, rect.h) / span
    ox = rect.x + (rect.w - (maxx - minx) * sc) / 2
    oy = rect.y + (rect.h + (maxz - minz) * sc) / 2
    return [(ox + (x - minx) * sc, oy - (z - minz) * sc) for x, z in track.center], sc, (minx, minz, ox, oy)


_preview_cache = {}


def draw_track_preview(kit, track, rect, t=0.0, thickness=6):
    """Track outline (pre-rendered once per track) plus a dot running around the lap."""
    s = kit.screen
    key = (id(track), rect.size, thickness)
    hit = _preview_cache.get(key)
    if hit is None:
        if len(_preview_cache) > 24:
            _preview_cache.clear()
        local = pygame.Rect(0, 0, rect.w, rect.h)
        pts, sc, _ = track_outline(track, local)
        pts = pts[::2]
        img = pygame.Surface((rect.w + 20, rect.h + 20), pygame.SRCALPHA)
        shifted = [(x + 10, y + 10) for x, y in pts]
        pygame.draw.lines(img, (0, 0, 0), True, shifted, thickness + 4)
        pygame.draw.lines(img, (200, 200, 200), True, shifted, thickness)
        pygame.draw.lines(img, (40, 40, 40), True, shifted, max(1, thickness - 4))
        # start/finish marker
        sx, sy = shifted[0]
        tx, tz = track.tangent[0]
        ax, ay = tz, tx            # screen-space across vector (z flipped)
        for k in range(-2, 2):
            for j in range(2):
                c = WHITE if (k + j) % 2 == 0 else BLACK
                ox = sx + ax * (k * 4 + 2) + tx * (j * 4 - 2)
                oy = sy + ay * (k * 4 + 2) - tz * (j * 4 - 2)
                pygame.draw.rect(img, c, (ox - 2, oy - 2, 4, 4))
        hit = _preview_cache[key] = (img, [(x - 10, y - 10) for x, y in shifted])
    img, pts = hit
    s.blit(img, (rect.x - 10, rect.y - 10))
    pts = [(rect.x + x, rect.y + y) for x, y in pts]
    if t is None:
        return
    # a dot running around the lap
    i = int((t * 0.08 % 1.0) * len(pts))
    pygame.draw.circle(s, WHITE, pts[i], 5)
    pygame.draw.circle(s, BLACK, pts[i], 5, 1)


# ---------------------------------------------------------------- menus
ITEM_HELP = {
    "TRACK": "PICK A CIRCUIT, OR RANDOM FOR A GENERATED ONE.",
    "SEED": "SAME SEED, SAME TRACK. CONFIRM ROLLS A NEW ONE.",
    "SURFACE": "GRIP, WEATHER AND TIME OF DAY.",
    "BOTS": "HOW MANY CARS ON THE GRID WITH YOU.",
    "DIFFICULTY": "BOT PACE AND HOW HARD THEY ATTACK CORNERS.",
    "LAPS": "RACE DISTANCE.",
    "CUP": "THE CALENDAR. POINTS 25-18-15-12-10-8 EVERY ROUND.",
    "CAR": "YOUR BUILD. CONFIRM TO OPEN THE GARAGE.",
    "P2 CAR": "PLAYER TWO'S BUILD, FROM YOUR PARTS. CONFIRM TO OPEN THE GARAGE.",
    "SPLIT SCREEN": "HOW TWO PLAYERS SHARE THE SCREEN.",
    "START RACE": "YOU START AT THE BACK. FINISH FIRST.",
    "START TRIAL": "STANDING-START RUNS AGAINST YOUR BEST-RUN GHOST.",
    "START DAILY RACE": "ONE TRACK AND GRID FOR EVERYONE, NEW EVERY DAY.",
    "START CHAMPIONSHIP": "FIVE ROUNDS. MOST POINTS TAKES THE TITLE.",
    "CAMERA": "CHASE, HIGH FAR VIEW, OR LOW BUMPER CAM.",
    "MINIMAP": "TRACK MAP IN THE TOP RIGHT CORNER.",
    "MUSIC": "MENU MUSIC VOLUME.",
    "SFX": "ENGINES, TYRES, IMPACTS AND MENU SOUNDS.",
    "SHOW FPS": "FRAME RATE COUNTER.",
    "QUALITY": "DRAW DISTANCE, SCENERY, EFFECTS. LOWER = MORE FPS.",
    "FPS CAP": "FRAME RATE LIMIT. OFF = AS FAST AS POSSIBLE.",
    "VSYNC": "NO TEARING, LOCKS TO MONITOR REFRESH. APPLIES ON RESTART.",
    "WINDOW": "WINDOW SIZE. YOU CAN ALSO DRAG THE WINDOW EDGES.",
    "RESOLUTION": "THE 3D WORLD IS DRAWN THIS SHARP WHILE YOU DRIVE. HIGHER SUITS BIG SCREENS, BUT COSTS FPS.",
    "FULLSCREEN": "TOGGLE FULLSCREEN.",
    "CONTROLS": "KEYBOARD AND CONTROLLER LAYOUT.",
    "BACK": "RETURN TO THE MAIN MENU.",
    "TUTORIAL": "A QUICK DRIVE THROUGH THE BASICS: THROTTLE, BRAKES, DRIFT, SLIPSTREAM.",
    "ABOUT": "VERSION AND CREDITS.",
    "HUD": "FULL: TIMING, TOWER, GAPS AND MAP. CLEAN: JUST POSITION AND SPEED.",
    "UNITS": "SPEED IN KILOMETRES OR MILES PER HOUR.",
    "MOTION FX": "SPEED LINES, CAMERA SHAKE AND THE WIDER VIEW AT SPEED.",
    "VIBRATION": "CONTROLLER RUMBLE.",
    "ASSIST": "BRAKING ASSIST SLOWS YOU FOR CORNERS IF YOU COME IN TOO FAST.",
    "P1 CAR": "PLAYER ONE'S BUILD. CONFIRM TO OPEN THE GARAGE.",
    "MODE": "RACE ON A CIRCUIT, OR CRUISE THE ENDLESS HIGHWAY TOGETHER.",
    "ROAD": "MOTORWAY, ONE-WAY, OR A TWO-WAY ROAD WITH ONCOMING TRAFFIC.",
    "HIGHWAY": "THE FREE-ROAM ROAD: MOTORWAY, ONE-WAY, OR TWO-WAY WITH ONCOMING TRAFFIC.",
    "TRAFFIC": "HOW BUSY THE HIGHWAY IS.",
    "RADIO": "MUSIC WHILE YOU DRIVE.",
    "DAY & WEATHER": "DAY TURNS TO NIGHT, RAIN AND SNOW COME AND GO (AND THE GRIP WITH THEM). OFF KEEPS YOUR SURFACE.",
    "START DRIVING": "DON'T HIT ANYTHING. THE DISTANCE IS YOUR SCORE.",
}

ACTIONS = ("throttle", "brake", "left", "right", "handbrake", "reset", "camera", "look")
ACTION_LABELS = {"throttle": "THROTTLE", "brake": "BRAKE / REVERSE", "left": "STEER LEFT",
                 "right": "STEER RIGHT", "handbrake": "HANDBRAKE / DRIFT", "reset": "RESET / RETRY",
                 "camera": "CHANGE CAMERA", "look": "LOOK BACK"}

VOLUME_KEYS = ("music", "sfx")

TIPS = [
    "TUCK IN BEHIND A CAR ON THE STRAIGHTS: THE SLIPSTREAM IS WORTH UP TO 7% TOP SPEED.",
    "HOLD THE REVS IN THE BAND ON THE REV COUNTER AT GREEN FOR A PERFECT START.",
    "SOFT TYRES GRIP HARDER. HARD TYRES ARE QUICKER ON THE STRAIGHTS.",
    "CHANGE CAMERA WITH C OR THE LEFT FACE BUTTON. HOLD Q OR THE LEFT BUMPER TO LOOK BEHIND.",
    "THE BOTS MAKE MORE MISTAKES WITH YOU RIGHT ON THEIR TAIL.",
    "THE DAILY RACE IS THE SAME FOR EVERYONE. A NEW TRACK EVERY DAY.",
    "WATCH IT BACK: EVERY RACE HAS A REPLAY WITH TV CAMERAS.",
    "IN THE RAIN, BRAKE EARLIER AND SQUEEZE THE THROTTLE.",
    "F12 SAVES A SCREENSHOT. PHOTO MODE (IN THE PAUSE MENU) SAVES 2560 x 1440 SHOTS.",
    "FREE ROAM: THE MOTORWAY HAS A BARRIER DOWN THE MIDDLE. THE TWO-WAY ROAD DOESN'T.",
    "EVERY KILOMETRE OF FREE ROAM PAYS CREDITS. CRASH AND THE RUN IS OVER.",
    "2 PLAYERS: RACE A FRIEND, OR CRUISE THE HIGHWAY TOGETHER IN SPLIT SCREEN.",
    "THE CITY LOOP IS LINED WITH CONCRETE. THERE'S NO RUN-OFF.",
]


def draw_icon(k, kind, center, col, bg, extra=None):
    """Mode-card pictograms, drawn as vectors so they stay crisp in both colourways."""
    s = k.screen
    cx, cy = center
    if kind == "flag":                      # chequered flag on a pole
        pygame.draw.line(s, col, (cx - 38, cy - 34), (cx - 38, cy + 40), 4)
        size = 13
        for c in range(5):
            wave = math.sin(c * 1.15) * 4
            for r in range(4):
                x = cx - 35 + c * size
                y = cy - 34 + r * size + wave
                rect = pygame.Rect(round(x), round(y), size, size)
                if (r + c) % 2 == 0:
                    pygame.draw.rect(s, col, rect)
        pygame.draw.lines(s, col, False, [(cx - 35 + c * size, cy - 34 + math.sin(c * 1.15) * 4)
                                          for c in range(6)], 2)
        pygame.draw.lines(s, col, False, [(cx - 35 + c * size, cy + 18 + math.sin(c * 1.15) * 4)
                                          for c in range(6)], 2)
        pygame.draw.line(s, col, (cx + 30, cy - 34 + math.sin(5 * 1.15) * 4),
                         (cx + 30, cy + 18 + math.sin(5 * 1.15) * 4), 2)
    elif kind == "trophy":
        cup = [(cx - 28, cy - 36), (cx + 28, cy - 36), (cx + 24, cy - 6), (cx + 10, cy + 8),
               (cx - 10, cy + 8), (cx - 24, cy - 6)]
        pygame.draw.polygon(s, col, cup)
        for sx in (-1, 1):
            pygame.draw.circle(s, col, (cx + sx * 30, cy - 22), 11, 4)
        pygame.draw.rect(s, col, (cx - 5, cy + 6, 10, 14))
        pygame.draw.polygon(s, col, [(cx - 20, cy + 20), (cx + 20, cy + 20), (cx + 24, cy + 30),
                                     (cx - 24, cy + 30)])
        pygame.draw.rect(s, col, (cx - 28, cy + 32, 56, 7))
        k.text("1", (cx, cy - 16), "h3", bg, anchor="center")
    elif kind == "watch":                   # stopwatch
        c = (cx, cy + 6)
        pygame.draw.circle(s, col, c, 33, 4)
        pygame.draw.rect(s, col, (cx - 7, cy - 38, 14, 8))
        pygame.draw.line(s, col, (cx, cy - 30), (cx, cy - 26), 4)
        pygame.draw.line(s, col, (cx + 24, cy - 22), (cx + 30, cy - 28), 4)
        for i in range(12):
            a = i * math.pi / 6
            r0 = 24 if i % 3 == 0 else 27
            pygame.draw.line(s, col, (c[0] + math.cos(a) * r0, c[1] + math.sin(a) * r0),
                             (c[0] + math.cos(a) * 29, c[1] + math.sin(a) * 29), 2)
        pygame.draw.polygon(s, col, [(c[0], c[1] - 3), (c[0] + 18, c[1] - 14), (c[0] + 3, c[1] + 2)])
        pygame.draw.circle(s, col, c, 4)
    elif kind == "duo":                     # two steering wheels: player one and player two
        for k_, (ox, oy) in enumerate(((-21, -4), (21, 6))):
            c = (cx + ox, cy + oy)
            if k_ == 1:
                pygame.draw.circle(s, bg, c, 31)
            pygame.draw.circle(s, col, c, 27, 5)
            pygame.draw.circle(s, col, c, 7)
            for a in (math.pi / 2, math.pi * 7 / 6, -math.pi / 6):
                pygame.draw.line(s, col, c, (c[0] + math.cos(a) * 24, c[1] + math.sin(a) * 24), 5)
            k.text(str(k_ + 1), (c[0], c[1] - 14), "tiny", col, anchor="center")
    elif kind == "road":                    # a road running off to the horizon
        hy = cy - 26
        pygame.draw.line(s, col, (cx - 46, hy), (cx + 46, hy), 2)
        pygame.draw.polygon(s, col, [(cx - 7, hy), (cx + 7, hy), (cx + 42, cy + 38), (cx - 42, cy + 38)], 3)
        for y0, y1 in ((hy + 6, hy + 13), (hy + 20, hy + 31), (hy + 40, hy + 58)):
            w0, w1 = 1 + (y0 - hy) * 0.06, 1 + (y1 - hy) * 0.06
            pygame.draw.polygon(s, col, [(cx - w0, y0), (cx + w0, y0), (cx + w1, y1), (cx - w1, y1)])
        pygame.draw.circle(s, col, (cx + 28, hy - 14), 8, 3)
    elif kind == "calendar":
        body = pygame.Rect(cx - 34, cy - 28, 68, 66)
        pygame.draw.rect(s, col, body, 4, border_radius=5)
        pygame.draw.rect(s, col, (body.x, body.y, body.w, 16), border_top_left_radius=5,
                         border_top_right_radius=5)
        for sx in (-16, 16):
            pygame.draw.rect(s, col, (cx + sx - 3, cy - 36, 6, 14), border_radius=2)
        k.text(str(extra or ""), (cx, cy + 15), "num_m", col, anchor="center")


class Menus:
    def __init__(self, kit):
        self.kit = kit
        self.hl_y = None          # animated highlight position (option lists)
        self.home_hl = None       # animated highlight position (home menu)
        self.card_lift = [0.0] * 6
        self.value_kick = {}      # label -> time of last change (value slide animation)
        self.hints_on = True      # off while a pop-up draws its own hint bar
        self._shade = None
        self._room = None
        self._corners = {}
        self._confetti = None

    def kick(self, label, direction, now):
        self.value_kick[label] = (now, direction)

    def hints(self, items):
        if self.hints_on:
            self.kit.hints(items, W / 2, H - 48)

    # ----------------------------------------------------------- shared
    def logo(self, x, y, anchor="topleft", alpha=255, sub="BEAT THE BOTS"):
        k = self.kit
        r = k.text("GREYLINE", (x, y), "logo", WHITE, anchor=anchor, spacing=10, alpha=alpha)
        k.slant(pygame.Rect(r.x + 6, r.bottom + 2, 74, 7), WHITE)
        if sub:
            k.text(sub, (r.x + 94, r.bottom + 6), "label", GREY, anchor="midleft", spacing=7, alpha=alpha)
        return r

    def header(self, crumb, title, x=72, y=40):
        """Breadcrumb + screen title + short white slash. Returns the y below it."""
        k = self.kit
        k.text(crumb, (x + 2, y), "tiny", GREY, spacing=5)
        r = k.text(title, (x, y + 18), "h2", WHITE, spacing=5)
        k.slant(pygame.Rect(x + 4, r.bottom + 8, 64, 6), WHITE)
        return r.bottom + 14

    def item_list(self, items, sel, values, x, y, width, now, dt, gaps=(), locked=(), row_h=36):
        """Option rows: label on the left, value with arrows on the right. Rows whose
        label starts with START are action buttons set apart at the bottom."""
        k = self.kit
        bh = row_h - 6
        ys = []
        yy = y
        for label, key, opts in items:
            if label.startswith("START"):
                yy += 16
            ys.append(yy)
            yy += row_h
            if label in gaps:
                yy += 10
        target = ys[sel]
        if self.hl_y is None or abs(self.hl_y - target) > 400:
            self.hl_y = target
        self.hl_y += (target - self.hl_y) * min(1.0, dt * 18)

        # idle buttons
        for (label, key, opts), iy in zip(items, ys):
            big = label.startswith("START")
            r = pygame.Rect(x - 16, iy - (5 if big else 0), width + 32, bh + (10 if big else 0))
            k.slant(r, (0, 0, 0), alpha=150 if big else 140)
            k.slant(r, edge=(200, 200, 200) if big else (78, 78, 78))
        # sliding selection: solid white slant with speed stripes, nudged right
        nudge = 10
        big_sel = items[sel][0].startswith("START")
        hr = pygame.Rect(x - 16 + nudge, self.hl_y - (5 if big_sel else 0), width + 32, bh + (10 if big_sel else 0))
        k.slant(hr, WHITE)
        k.stripes(hr)

        for i, (label, key, opts) in enumerate(items):
            iy = ys[i]
            on = abs(self.hl_y - iy) < row_h / 2
            dead = key in locked
            col = BLACK if on else ((120, 120, 120) if dead else (205, 205, 205))
            dx = nudge + 12 if on else 0          # clear the speed stripes
            cy = iy + bh / 2
            if label.startswith("START"):
                k.text(label, (x + 16 + dx, cy), "h3" if on else "body", col if on else WHITE,
                       anchor="midleft", spacing=4)
                if on:
                    k.triangle((x + width - 4 + nudge, cy), 8, "right", BLACK)
                continue
            k.text(label, (x + 16 + dx, cy), "body", col, anchor="midleft", spacing=3)
            right = x + width - 10 + (nudge if on else 0)
            if key:
                val = values[key]
                val = ("ON" if val else "OFF") if isinstance(val, bool) else str(val)
                if key == "seed":
                    val = f"#{val}"
                elif key == "window":
                    val = val.replace("x", " × ")
                kick = self.value_kick.get(label)
                off = 0
                if kick and now - kick[0] < 0.18:
                    off = (1 - (now - kick[0]) / 0.18) * 14 * kick[1]
                if key in VOLUME_KEYS:
                    lvl = values[key]
                    seg_w, gap = 9, 3
                    total = 10 * seg_w + 9 * gap
                    x0 = right - 22 - total
                    for sgi in range(10):
                        r = pygame.Rect(x0 + sgi * (seg_w + gap), cy - 8, seg_w, 16)
                        k.slant(r, col if sgi < lvl else None, None if sgi < lvl else col, skew=4)
                    vr = pygame.Rect(x0, cy - 8, total, 16)
                else:
                    font = "label" if key in ("car", "car2") else "body"
                    vr = k.text(val, (right - 22 + off, cy), font, col, anchor="midright", spacing=2)
                    if key in ("car", "car2"):
                        if i == sel:
                            k.triangle((right - 6, cy), 7, "right", BLACK)
                        continue
                if i == sel and not dead:
                    k.triangle((vr.left - 16, cy), 6, "left", BLACK)
                    k.triangle((right - 6, cy), 6, "right", BLACK)
            elif i == sel:
                k.triangle((right - 6, cy), 7, "right", BLACK)
        return ys

    def help_line(self, label, x, y, text=None):
        k = self.kit
        text = ITEM_HELP.get(label, "") if text is None else text
        if text:
            k.triangle((x + 4, y), 5, "right", WHITE)
            k.text(text, (x + 16, y), "tiny", (210, 210, 210), anchor="midleft", spacing=2)

    def _corner_count(self, scenery):
        hit = self._corners.get(id(scenery))
        if hit is None:
            hit, prev = 0, 0
            for c in scenery.corner:
                if c and c != prev:
                    hit += 1
                prev = c
            self._corners[id(scenery)] = hit
        return hit

    def track_card(self, card, track, scenery, surface, extra, now, busy, help_label, title="TRACK", best="--"):
        """Right-hand card: track name, animated outline, stats, surface, help text."""
        k = self.kit
        k.panel(card, alpha=170, border=70, radius=10)
        k.text(title, (card.x + 28, card.y + 24), "label", GREY, spacing=5)
        k.text(track.name, (card.x + 28, card.y + 44), "h3", WHITE, spacing=2)
        prev = pygame.Rect(card.x + 30, card.y + 100, card.w - 60, 226)
        if busy:
            # a new random seed is being generated (debounced while scrolling)
            dots = "." * (1 + int(now * 4) % 3)
            k.text("GENERATING" + dots, prev.center, "label", GREY, anchor="center", spacing=5)
        else:
            draw_track_preview(k, track, prev, now)
        stats = [
            ("LENGTH", f"{track.n * SEG_LEN / 1000:.2f} KM"),
            ("CORNERS", str(self._corner_count(scenery))),
            ("BEST RACE LAP", best),
            extra,
        ]
        sx = card.x + 28
        sy = card.y + 350
        for i, (lab, val) in enumerate(stats):
            cx = sx + (i % 2) * 210
            cy = sy + (i // 2) * 56
            k.text(lab, (cx, cy), "tiny", GREY, spacing=4)
            k.text(val, (cx, cy + 17), "num_s", WHITE, mono=True)
        k.text(surface, (sx, card.y + 466), "label", WHITE, spacing=5)
        k.text(THEMES[surface]["desc"], (sx, card.y + 490), "tiny", GREY, spacing=2)
        pygame.draw.line(k.screen, (70, 70, 70), (sx, card.y + 524), (card.right - 28, card.y + 524))
        self.help_line(help_label, sx, card.y + 552)

    # ----------------------------------------------------------- home
    def _home_shade(self):
        """Left-to-right darkening for the menu, plus top and bottom bands (built once)."""
        if self._shade is None:
            s = pygame.Surface((W, H), pygame.SRCALPHA)
            for x in range(900):
                a = int(232 * (1 - x / 900) ** 1.7)
                pygame.draw.line(s, (0, 0, 0, a), (x, 0), (x, H))
            band = pygame.Surface((W, H), pygame.SRCALPHA)
            for y in range(170):
                pygame.draw.line(band, (0, 0, 0, int(200 * (1 - y / 170) ** 1.4)), (0, y), (W, y))
            for y in range(180):
                pygame.draw.line(band, (0, 0, 0, int(215 * (y / 180) ** 1.6)), (0, H - 180 + y), (W, H - 180 + y))
            s.blit(band, (0, 0))
            try:
                s = s.convert_alpha()
            except pygame.error:
                pass
            self._shade = s
        return self._shade

    def home(self, items, sel, stats, live, now, dt, since, pad_name):
        """Title screen over the live attract race. items: (label, sub, locked)."""
        k = self.kit
        k.screen.blit(self._home_shade(), (0, 0))
        x = 76
        la = ease_out(since / 0.5)
        self.logo(x, 66 - (1 - la) * 16, alpha=int(255 * la))

        top, row = 292, 62
        target = top + sel * row
        if self.home_hl is None:
            self.home_hl = target
        self.home_hl += (target - self.home_hl) * min(1.0, dt * 16)
        ba = ease_out((since - 0.15) / 0.35)
        bar = pygame.Rect(x - 24 - (1 - ba) * 560, self.home_hl, 540, 56)
        k.slant(bar, WHITE)
        k.stripes(bar, count=3)
        for i, (label, sub, locked) in enumerate(items):
            iy = top + i * row
            a = ease_out((since - 0.1 - i * 0.06) / 0.4)
            if a <= 0:
                continue
            slide = (1 - a) * -50
            on = abs(self.home_hl - iy) < row / 2
            col = BLACK if on else ((95, 95, 95) if locked else (220, 220, 220))
            tx = x + (48 if on else 22) + slide
            r = k.text(label, (tx, iy + 28), "menu", col, anchor="midleft", spacing=6, alpha=int(255 * a))
            if locked:
                chip = pygame.Rect(r.right + 16, iy + 19, 64, 20)
                k.slant(chip, edge=col, skew=6)
                k.text("SOON", (chip.centerx + 1, chip.centery), "tiny", col, anchor="center", spacing=3)
            if on and sub:
                k.text(sub, (bar.right - 40, iy + 28), "tiny", (80, 80, 80), anchor="midright", spacing=3)
                k.triangle((bar.right - 22, iy + 28), 6, "right", BLACK)

        # career strip, top right
        sa = ease_out((since - 0.3) / 0.4)
        sx = W - 72
        for lab, val in reversed(stats):
            vr = k.text(str(val), (sx, 74), "num_m", WHITE, anchor="topright", mono=True, alpha=int(255 * sa),
                        shadow=True)
            lr = k.text(lab, (sx, 54), "tiny", (185, 185, 185), anchor="topright", spacing=4, alpha=int(255 * sa),
                        shadow=True)
            sx = min(vr.left, lr.left) - 22
            if lab != stats[0][0]:
                pygame.draw.line(k.screen, (80, 80, 80), (sx + 10, 58), (sx + 10, 110))
                sx -= 14
        if pad_name:
            k.text("CONTROLLER  ·  " + pad_name, (W - 72, 126), "tiny", GREY, anchor="topright", spacing=2)

        # broadcast-style lower third: what the attract race is showing
        name, surface = live
        tw = k.size(name, "label", spacing=4)[0]
        sw = k.size(surface, "tiny", spacing=4)[0]
        right = W - 72
        y = H - 112
        k.text(surface, (right, y + 12), "tiny", GREY, anchor="midright", spacing=4)
        k.text(name, (right - sw - 24, y + 12), "label", WHITE, anchor="midright", spacing=4)
        chip = pygame.Rect(0, 0, 70, 24)
        chip.midright = (right - sw - 24 - tw - 18, y + 12)
        k.slant(chip, WHITE, skew=7)
        pulse = 0.5 + 0.5 * math.sin(now * 5)
        pygame.draw.circle(k.screen, (int(70 * pulse),) * 3, (chip.x + 17, chip.centery), 4)
        k.text("LIVE", (chip.centerx + 7, chip.centery), "tiny", BLACK, anchor="center", spacing=2)

        # a rotating racing tip
        i = int(now / 7) % len(TIPS)
        ta = clamp(min(now % 7, 7 - now % 7) / 0.5, 0, 1) * ease_out((since - 0.6) / 0.5)
        if ta > 0:
            k.slant(pygame.Rect(76, H - 92, 36, 18), WHITE, skew=6)
            k.text("TIP", (95, H - 83), "tiny", BLACK, anchor="center", spacing=2)
            k.text(TIPS[i], (126, H - 83), "tiny", (205, 205, 205), anchor="midleft", spacing=2,
                   alpha=int(255 * ta), shadow=True)

        self.hints([("nav", "SELECT"), ("confirm", "CONFIRM"), ("back", "QUIT")])

    # ----------------------------------------------------------- play pop-up
    def play_popup(self, cards, sel, since, dt):
        """Mode select: six slanted cards, two rows of three, over the dimmed attract race."""
        k = self.kit
        a = ease_out(since / 0.22)
        k.darken(195 * a)
        k.text("PLAY", (W / 2, 50 - (1 - a) * 10), "tiny", GREY, anchor="midtop", spacing=7,
               alpha=int(255 * a))
        k.text("SELECT MODE", (W / 2, 70 - (1 - a) * 10), "h2", WHITE, anchor="midtop", spacing=6,
               alpha=int(255 * a))
        cw, ch, gx, gy, sk = 374, 200, 18, 22, 26
        cols = 3
        x0 = (W - (cols * cw + (cols - 1) * gx)) / 2
        for i, card in enumerate(cards):
            target = -10 if i == sel else 0
            self.card_lift[i] += (target - self.card_lift[i]) * min(1.0, dt * 14)
            ca = ease_out((since - 0.03 - i * 0.04) / 0.32)
            if ca <= 0:
                continue
            row, col = divmod(i, cols)
            r = pygame.Rect(round(x0 + col * (cw + gx) - row * 18),
                            round(160 + row * (ch + gy) + self.card_lift[i] + (1 - ca) * 50), cw, ch)
            self.mode_card(r, card, i == sel, sk, i)
        k.hints([("hsel", "SELECT"), ("confirm", "OPEN"), ("back", "BACK")], W / 2, H - 48)

    def mode_card(self, r, card, on, sk, idx):
        """A wide mode card: number and pictogram on the left, the words on the right."""
        k = self.kit
        s = k.screen
        if on:
            k.slant(r, WHITE, skew=sk)
        else:
            k.slant(r, (0, 0, 0), alpha=175, skew=sk)
            k.slant(r, edge=(95, 95, 95), skew=sk)
        fg = BLACK if on else WHITE
        sub = (75, 75, 75) if on else GREY
        bg = WHITE if on else BLACK

        def lx(y):                      # left edge, following the slanted side
            return r.x + sk * (1 - (y - r.y) / r.h)

        tag = pygame.Rect(lx(r.y + 18) + 22, r.y + 18, 44, 22)
        k.slant(tag, fg, skew=7)
        k.text(f"{idx + 1:02d}", (tag.centerx + 1, tag.centery), "label", bg, anchor="center", spacing=1)
        if card.get("badge"):
            k.text(card["badge"], (r.right - 22, r.y + 29), "tiny", fg, anchor="midright", spacing=3)
        draw_icon(k, card["icon"], (r.x + 96, r.centery + 6), fg, bg, card.get("day"))
        tx = r.x + 164
        room = r.right - 20 - tx
        for font, sp in (("h3", 3), ("h3", 1), ("card", 2), ("card", 0), ("body", 1)):
            if k.size(card["title"], font, spacing=sp)[0] <= room:
                break
        k.text(card["title"], (tx, r.y + 52), font, fg, spacing=sp)
        for j, line in enumerate(card["desc"]):
            k.text(line, (tx + 1, r.y + 96 + j * 20), "tiny", sub, spacing=1)
        yb = r.bottom - 42
        pygame.draw.line(s, (180, 180, 180) if on else (70, 70, 70), (tx, yb), (r.right - 22, yb))
        tag_text = card["tag"]
        while k.size(tag_text, "tiny", spacing=3)[0] > room and len(tag_text) > 6:
            tag_text = tag_text[:-2]
        k.text(tag_text, (tx, yb + 12), "tiny", fg, spacing=3)

    # ----------------------------------------------------------- event setup
    def setup(self, crumb, title, items, sel, values, locked, side, now, dt):
        """Event setup: options on the left, track / calendar card on the right."""
        y = self.header(crumb, title)
        gaps = ("P2 CAR", "SPLIT SCREEN") if any(it[0] == "P2 CAR" for it in items) else ("CAR",)
        self.item_list(items, sel, values, 92, max(y + 30, 176), 400, now, dt, gaps=gaps, locked=locked)
        card = pygame.Rect(W - 520, 50, 450, 596)
        label = items[sel][0]
        if side["kind"] == "track":
            self.track_card(card, side["track"], side["scenery"], side["surface"], side["extra"],
                            now, side["busy"], label, side.get("title", "TRACK"), side.get("best", "--"))
        elif side["kind"] == "cruise":
            self.cruise_card(card, side, now, label)
        else:
            self.calendar_card(card, side["cup"], side["rounds"], side.get("current", -1),
                               side.get("results", []), now, ITEM_HELP.get(label, ""))
        keys = [("nav", "SELECT")]
        if any(key and key not in locked for _, key, _ in items):
            keys.append(("change", "CHANGE"))
        self.hints(keys + [("confirm", "CONFIRM"), ("back", "BACK")])

    def cruise_card(self, card, side, now, help_label):
        """Free roam: the road ahead (animated), your distances, the road and traffic."""
        from highway import ROADS
        k = self.kit
        s = k.screen
        k.panel(card, alpha=170, border=70, radius=10)
        k.text("THE HIGHWAY", (card.x + 28, card.y + 24), "label", GREY, spacing=5)
        k.text(side["road"], (card.x + 28, card.y + 44), "h3", WHITE, spacing=2)
        prev = pygame.Rect(card.x + 30, card.y + 100, card.w - 60, 226)
        self._road_preview(prev, side["road"], now)
        mi = side["units"] == "MPH"

        def dist(m):
            return f"{m / 1609.34:.1f} MI" if mi else f"{m / 1000:.1f} KM"
        stats = [("BEST RUN", dist(side["best"]) if side["best"] else "--"),
                 ("TOTAL DRIVEN", dist(side["total"])),
                 ("RUNS", str(side["runs"])),
                 ("TRAFFIC", side["traffic"])]
        sx, sy = card.x + 28, card.y + 350
        for i, (lab, val) in enumerate(stats):
            cx = sx + (i % 2) * 210
            cy = sy + (i // 2) * 56
            k.text(lab, (cx, cy), "tiny", GREY, spacing=4)
            k.text(val, (cx, cy + 17), "num_s", WHITE, mono=True)
        k.text(side["surface"], (sx, card.y + 466), "label", WHITE, spacing=5)
        k.text(ROADS[side["road"]]["desc"], (sx, card.y + 490), "tiny", GREY, spacing=2)
        pygame.draw.line(s, (70, 70, 70), (sx, card.y + 524), (card.right - 28, card.y + 524))
        self.help_line(help_label, sx, card.y + 552)

    def _road_preview(self, r, road, now):
        """A little road in perspective, lane lines streaming towards you, traffic ahead."""
        from highway import ROADS
        k = self.kit
        s = k.screen
        sp = ROADS[road]
        lanes = sp["fwd"] + sp["back"]
        hy = r.y + 40
        cx = r.centerx
        top_w, bot_w = 10, r.w * 0.96
        pygame.draw.line(s, (90, 90, 90), (r.x, hy), (r.right, hy), 1)

        def x_at(u, y):                       # u: -1..1 across the road, at screen row y
            f = (y - hy) / (r.bottom - hy)
            return cx + u * (top_w + (bot_w - top_w) * f) / 2

        pygame.draw.polygon(s, (40, 40, 40), [(x_at(-1, hy), hy), (x_at(1, hy), hy),
                                              (x_at(1, r.bottom), r.bottom), (x_at(-1, r.bottom), r.bottom)])
        for u in (-1, 1):
            pygame.draw.line(s, (220, 220, 220), (x_at(u * 0.97, hy), hy), (x_at(u * 0.97, r.bottom), r.bottom), 2)
        for j in range(1, lanes):
            u = -1 + 2 * j / lanes
            mid = sp["back"] and j == sp["back"]
            if mid:
                pygame.draw.line(s, (220, 220, 220), (x_at(u, hy), hy), (x_at(u, r.bottom), r.bottom),
                                 3 if sp["barrier"] else 2)
                continue
            for d in range(8):                 # dashes rushing towards you
                z = (d / 8 + now * 0.9) % 1.0
                y0 = hy + (r.bottom - hy) * z ** 2.2
                y1 = hy + (r.bottom - hy) * min(1.0, (z + 0.055)) ** 2.2
                pygame.draw.line(s, (200, 200, 200), (x_at(u, y0), y0), (x_at(u, y1), y1), max(1, int(3 * z)))
        for j, phase in enumerate((0.2, 0.55, 0.8)):      # cars ahead, slowly closing
            z = (phase + now * 0.12 * (1 + j * 0.3)) % 1.0
            y = hy + (r.bottom - hy - 20) * z ** 2.2 + 4
            lane = (j * 2 + 1) % lanes
            u = -1 + 2 * (lane + 0.5) / lanes
            w = 6 + 30 * z ** 2.2
            box = pygame.Rect(0, 0, w, w * 0.55)
            box.midbottom = (x_at(u, y), y)
            pygame.draw.rect(s, (150, 150, 150) if j % 2 else (210, 210, 210), box, border_radius=2)
            pygame.draw.rect(s, (20, 20, 20), box, 1, border_radius=2)

    def cruise_results(self, res, sel, items, since, reward, units):
        """The run is over: how far you got."""
        k = self.kit
        a = ease_out(since / 0.5)
        mi = units == "MPH"
        dist = res.get("distance", 0.0)
        val = f"{dist / 1609.34:.2f}" if mi else f"{dist / 1000:.2f}"
        unit = "MI" if mi else "KM"
        k.text("CRASHED", (W / 2, 56 - (1 - a) * 30), "h1", WHITE, anchor="midtop", spacing=10, alpha=int(255 * a))
        k.text("THE RUN IS OVER. THE ROAD GOES ON.", (W / 2, 160), "label", GREY, anchor="midtop", spacing=6,
               alpha=int(255 * a))
        ra = ease_out((since - 0.2) / 0.45)
        vr = k.text(val, (W / 2 - 24, 290 + (1 - ra) * 20), "num_xl", WHITE, anchor="center", mono=True,
                    alpha=int(255 * ra))
        k.text(unit, (vr.right + 12, vr.bottom - 18), "h3", GREY, anchor="bottomleft", alpha=int(255 * ra))
        if res.get("new_best"):
            chip = pygame.Rect(0, 0, 150, 30)
            chip.midtop = (W / 2, vr.bottom + 6)
            k.slant(chip, WHITE, skew=9)
            k.stripes(chip, count=2)
            k.text("NEW BEST", (chip.centerx + 6, chip.centery), "label", BLACK, anchor="center", spacing=4)
        m, sec = divmod(int(res.get("time", 0)), 60)
        top = res.get("top", 0.0) * (1.864 if mi else 3.0)
        best = res.get("best", 0.0)
        stats = [("TIME", f"{m}:{sec:02d}"), ("TOP SPEED", f"{top:.0f} {'MPH' if mi else 'KM/H'}"),
                 ("BEST RUN", f"{best / 1609.34:.2f} MI" if mi else f"{best / 1000:.2f} KM")]
        sa = ease_out((since - 0.4) / 0.4)
        for i, (lab, v) in enumerate(stats):
            x = W / 2 + (i - 1) * 230
            k.text(lab, (x, 404), "tiny", GREY, anchor="midtop", spacing=4, alpha=int(255 * sa))
            k.text(v, (x, 424), "num_s", WHITE, anchor="midtop", mono=True, alpha=int(255 * sa))
        by = 494
        if reward:
            k.text(reward, (W / 2, by - 6), "label", WHITE, anchor="midtop", spacing=4, alpha=int(255 * sa))
            by += 34
        bw = 250
        for i, item in enumerate(items):
            r = pygame.Rect(0, 0, bw, 48)
            r.center = (W / 2 + (i - (len(items) - 1) / 2) * (bw + 24), by + 24)
            k.button(r, item, i == sel)
        self.hints([("hsel", "SELECT"), ("confirm", "CONFIRM")])

    def calendar_card(self, card, title, rounds, current, results, now, help_text):
        """Championship calendar: one row per round with a mini map and the result."""
        k = self.kit
        k.panel(card, alpha=170, border=70, radius=10)
        k.text("CALENDAR", (card.x + 28, card.y + 24), "label", GREY, spacing=5)
        k.text(title, (card.x + 28, card.y + 44), "h3", WHITE, spacing=2)
        for i, (trk, surface) in enumerate(rounds):
            ry = card.y + 98 + i * 82
            row = pygame.Rect(card.x + 30, ry, card.w - 56, 70)
            nxt = i == current
            done = i < len(results)
            if nxt:
                k.slant(row, WHITE, skew=14)
            else:
                k.slant(row, (0, 0, 0), alpha=120, skew=14)
                k.slant(row, edge=(70, 70, 70), skew=14)
            fg = BLACK if nxt else (WHITE if not done else (170, 170, 170))
            sub = (70, 70, 70) if nxt else GREY
            k.text(f"R{i + 1}", (row.x + 26, row.centery), "h3", fg, anchor="midleft")
            mini = pygame.Rect(row.x + 76, ry + 12, 46, 46)
            if nxt:
                pygame.draw.rect(k.screen, BLACK, mini.inflate(10, 10), border_radius=4)
            if trk is None:                  # wildcard: drawn when the season starts
                k.text("?", mini.center, "h3", sub, anchor="center")
            else:
                draw_track_preview(k, trk, mini, now if nxt else None, thickness=3)
            k.text(trk.name if trk else "RANDOM TRACK", (row.x + 140, ry + 22), "body", fg,
                   anchor="midleft", spacing=2)
            k.text(surface, (row.x + 140, ry + 48), "tiny", sub, anchor="midleft", spacing=3)
            if done:
                pos, pts = results[i]
                k.text(f"P{pos}", (row.right - 74, row.centery), "num_s", fg, anchor="midright")
                k.text(f"+{pts}", (row.right - 22, row.centery), "label", sub, anchor="midright")
            elif nxt:
                k.text("NEXT", (row.right - 24, row.centery), "label", BLACK, anchor="midright", spacing=4)
        pygame.draw.line(k.screen, (70, 70, 70), (card.x + 28, card.y + 524), (card.right - 28, card.y + 524))
        self.help_line(None, card.x + 28, card.y + 552, help_text)

    # ----------------------------------------------------------- settings / controls
    def settings(self, items, sel, values, now, dt, gaps, crumb="MENU"):
        k = self.kit
        self.header(crumb, "SETTINGS")
        x, width = W / 2 - 300, 600
        visible = 13                          # the list scrolls to keep the selection in view
        start = int(clamp(sel - visible // 2, 0, max(0, len(items) - visible)))
        if start != getattr(self, "_set_start", start):
            self.hl_y = None
        self._set_start = start
        self.item_list(items[start:start + visible], sel - start, values, x, 140, width, now, dt,
                       gaps=gaps, row_h=33)
        if start > 0:
            k.triangle((x + width + 40, 150), 7, "up", GREY)
        if start + visible < len(items):
            k.triangle((x + width + 40, 590), 7, "down", GREY)
        self.help_line(items[sel][0], x - 16, H - 80)
        self.hints([("nav", "SELECT"), ("change", "CHANGE"), ("confirm", "CONFIRM"), ("back", "BACK")])

    def controls(self, keymap, tab, sel, capture, pad_name, now):
        """Rebindable keys: a tab per key set (one player / player 1 / player 2), a row per
        driving action showing its keys and the (fixed) controller button."""
        k = self.kit
        self.header("SETTINGS", "CONTROLS")
        tabs = [("solo", "ONE PLAYER"), ("p1", "PLAYER 1"), ("p2", "PLAYER 2")]
        tx = W / 2 - 330
        for i, (ks, name) in enumerate(tabs):
            r = pygame.Rect(tx + i * 222, 128, 206, 38)
            if ks == tab:
                k.slant(r, WHITE)
                k.text(name, (r.centerx + 4, r.centery), "label", BLACK, anchor="center", spacing=4)
            else:
                k.slant(r, (0, 0, 0), alpha=150)
                k.slant(r, edge=(90, 90, 90))
                k.text(name, (r.centerx + 4, r.centery), "label", (190, 190, 190), anchor="center", spacing=4)
        col_kb, col_pad = W / 2 + 40, W / 2 + 250
        y = 196
        k.text("KEYBOARD", (col_kb, y), "tiny", GREY, spacing=4)
        k.text("CONTROLLER", (col_pad, y), "tiny", GREY, spacing=4)
        y += 26
        pad_action = {"throttle": "throttle", "brake": "brake", "left": "steer", "right": "steer",
                      "handbrake": "drift", "reset": "reset", "camera": "camera", "look": "look"}
        rows = list(ACTIONS) + ["RESET TO DEFAULTS"]
        for i, act in enumerate(rows):
            r = pygame.Rect(W / 2 - 354, y + i * 40, 708, 34)
            on = i == sel
            if on:
                k.slant(r, WHITE)
                k.stripes(r)
            else:
                k.slant(r, (0, 0, 0), alpha=140)
                k.slant(r, edge=(70, 70, 70))
            fg = BLACK if on else WHITE
            if act == "RESET TO DEFAULTS":
                k.text(act, (r.x + 52, r.centery), "body", fg, anchor="midleft", spacing=3)
                continue
            k.text(ACTION_LABELS[act], (r.x + 52, r.centery), "body", fg, anchor="midleft", spacing=3)
            if capture and on:
                blink = (now * 2.5) % 1 < 0.7
                k.text("PRESS A KEY..." if blink else "", (col_kb, r.centery), "label", BLACK,
                       anchor="midleft", spacing=4)
            else:
                k.text(keymap.label(tab, act), (col_kb, r.centery), "label", fg, anchor="midleft", spacing=3)
            if tab != "p1" or pad_name:
                k.prompt(pad_action[act], col_pad, r.centery - 14, "pad")
        y += len(rows) * 40 + 10
        if tab == "solo":
            note = "ONE PLAYER: EVERY CONNECTED CONTROLLER DRIVES YOUR CAR."
        else:
            note = "TWO PLAYERS: WITH TWO CONTROLLERS, PAD 1 IS P1 AND PAD 2 IS P2. WITH ONE, IT'S P2'S."
        k.text(note, (W / 2, y), "tiny", GREY, anchor="midtop", spacing=2)
        status = ("CONNECTED  ·  " + pad_name) if pad_name else "NO CONTROLLER  ·  PLUG ONE IN ANY TIME"
        k.text(status, (W / 2, y + 24), "tiny", WHITE if pad_name else GREY, anchor="midtop", spacing=3)
        if capture:
            self.hints([("back", "CANCEL")])
        else:
            self.hints([("nav", "SELECT"), ("hsel", "TAB"), ("confirm", "REBIND"), ("back", "BACK")])

    # ----------------------------------------------------------- championship
    def standings_table(self, rows, x, y, width, since, gained=None):
        """rows: (name, pts, wins, is_player). gained: name -> points from the last round."""
        k = self.kit
        cols = {"pos": x + 26, "name": x + 98, "wins": x + width - 250, "pts": x + width - 120,
                "gain": x + width - 28}
        k.text("POS", (cols["pos"], y), "tiny", GREY, spacing=4)
        k.text("DRIVER", (cols["name"], y), "tiny", GREY, spacing=4)
        k.text("WINS", (cols["wins"], y), "tiny", GREY, anchor="topright", spacing=4)
        k.text("PTS", (cols["pts"], y), "tiny", GREY, anchor="topright", spacing=4)
        y += 26
        for i, (name, pts, wins, me) in enumerate(rows):
            ra = ease_out((since - 0.15 - i * 0.06) / 0.35)
            if ra <= 0:
                continue
            slide = (1 - ra) * 50
            row = pygame.Rect(x + slide, y + i * 46, width, 40)
            if me:
                k.slant(row, WHITE)
                k.stripes(row)
            else:
                k.slant(row, (0, 0, 0), alpha=150)
                k.slant(row, edge=(70, 70, 70))
            col = BLACK if me else WHITE
            sub = (70, 70, 70) if me else GREY
            k.text(str(i + 1), (cols["pos"] + slide + (14 if me else 0), row.centery), "num_s", col,
                   anchor="midleft")
            k.text(name, (cols["name"] + slide, row.centery), "body", col, anchor="midleft", spacing=2)
            k.text(str(wins), (cols["wins"] + slide, row.centery), "num_s", sub, anchor="midright", mono=True)
            k.text(str(pts), (cols["pts"] + slide, row.centery), "num_s", col, anchor="midright", mono=True)
            g = gained.get(name) if gained else None
            if g:
                k.text(f"+{g}", (cols["gain"] + slide, row.centery), "label", sub, anchor="midright")
        return y + len(rows) * 46

    def hub(self, cup, round_label, rows, gained, buttons, sel, side, since, now, dt, rival=""):
        """Between rounds: standings on the left, calendar on the right, actions below."""
        k = self.kit
        self.header("CHAMPIONSHIP", cup)
        k.text(round_label, (76, 150), "label", WHITE, spacing=5)
        bottom = self.standings_table(rows, 76, 186, 600, since, gained)
        if rival:
            k.slant(pygame.Rect(76, bottom + 12, 8, 20), WHITE, skew=4)
            k.text(rival, (96, bottom + 22), "label", (210, 210, 210), anchor="midleft", spacing=3)
        bx = 76
        for i, label in enumerate(buttons):
            bw = 252 if i == 0 else 180            # the main action gets the long button
            r = pygame.Rect(bx, 560, bw, 46)
            k.button(r, label, i == sel, spacing=2)
            bx += bw + 14
        card = pygame.Rect(W - 520, 50, 450, 596)
        self.calendar_card(card, side["title"], side["rounds"], side["current"], side["results"], now,
                           side["help"][sel])
        self.hints([("hsel", "SELECT"), ("confirm", "CONFIRM"), ("back", "MENU")])

    def podium(self, title, sub, top3, rest, since, dt, bonus=""):
        """Season finale: three podium blocks, falling paper, final points."""
        k = self.kit
        s = k.screen
        # paper confetti in greys, drifting down
        if self._confetti is None:
            rng = random.Random(4)
            self._confetti = [(rng.uniform(0, W), rng.uniform(40, 110), rng.uniform(0, 1000),
                               rng.uniform(4, 9), rng.choice((255, 220, 170, 120)), rng.uniform(1, 4))
                              for _ in range(90)]
        ca = clamp((since - 0.9) / 0.6, 0, 1)
        if ca > 0:
            for x0, speed, ph, size, shade, spin in self._confetti:
                y = (since * speed + ph) % (H + 40) - 20
                x = x0 + math.sin(since * 1.3 + ph) * 18
                a = since * spin + ph
                c, sn = math.cos(a) * size, math.sin(a) * size * 0.5
                pygame.draw.polygon(s, (shade,) * 3, [(x - c, y - sn), (x + sn, y - c * 0.4),
                                                      (x + c, y + sn), (x - sn, y + c * 0.4)])
        a = ease_out(since / 0.5)
        k.text(sub, (W / 2, 50), "label", GREY, anchor="midtop", spacing=6, alpha=int(255 * a))
        k.text(title, (W / 2, 76 - (1 - a) * 20), "h1", WHITE, anchor="midtop", spacing=10, alpha=int(255 * a))
        if bonus:
            ba = ease_out((since - 1.0) / 0.4)
            k.text(bonus, (W / 2, 176), "label", WHITE, anchor="midtop", spacing=5, alpha=int(255 * ba))
        base = 560
        spots = [(0, W / 2, 230, 196, 1.0, "num_xl"), (1, W / 2 - 250, 210, 146, 0.65, "num_l"),
                 (2, W / 2 + 250, 210, 108, 0.35, "num_l")]
        shades = (WHITE, (205, 205, 205), (160, 160, 160))
        for idx, cx, bw, bh, delay, font in spots:
            if idx >= len(top3):
                continue
            name, pts, me = top3[idx]
            u = ease_out((since - delay) / 0.55)
            if u <= 0:
                continue
            h = bh * u
            r = pygame.Rect(0, 0, bw, max(2, h))
            r.midbottom = (cx, base)
            k.slant(r, shades[idx], skew=18)
            if u > 0.6:
                k.text(str(idx + 1), (r.centerx + 6, r.y + min(r.h / 2, 70)), font, BLACK, anchor="center")
            na = ease_out((since - delay - 0.35) / 0.4)
            if na > 0:
                k.text(name, (cx + 4, r.y - 46), "h3", WHITE, anchor="midbottom", spacing=3, alpha=int(255 * na))
                k.text(f"{pts} PTS", (cx + 4, r.y - 18), "label", GREY, anchor="midbottom", spacing=4,
                       alpha=int(255 * na))
        if rest:
            ra = ease_out((since - 1.3) / 0.5)
            parts = [f"{ordinal_short(i + 4)}  {name}  {pts}" for i, (name, pts, _) in enumerate(rest)]
            k.text("     ·     ".join(parts), (W / 2, base + 14), "label", (190, 190, 190), anchor="midtop",
                   spacing=3, alpha=int(255 * ra))
        if since > 1.2:
            r = pygame.Rect(0, 0, 280, 48)
            r.center = (W / 2, H - 80)
            k.button(r, "CONTINUE", True)
        self.hints([("confirm", "CONTINUE")])

    # ----------------------------------------------------------- garage
    def _showroom(self):
        """Dark studio: back wall, lit floor, a pool of light on the turntable (built once)."""
        if self._room is None:
            room = pygame.Surface((W, H))
            hz = 452
            for y in range(H):
                if y < hz:
                    c = int(3 + 19 * (y / hz) ** 2.2)
                else:
                    c = int(30 - 24 * ((y - hz) / (H - hz)) ** 0.6)
                pygame.draw.line(room, (c, c, c), (0, y), (W, y))
            glow = pygame.Surface((W, H), pygame.SRCALPHA)
            cx, cy = 420, 512
            for i in range(36, 0, -1):
                rect = pygame.Rect(0, 0, 24 * i, 6.4 * i)
                rect.center = (cx, cy)
                pygame.draw.ellipse(glow, (255, 255, 255, 5), rect)
            room.blit(glow, (0, 0))
            for i, (rw, shade) in enumerate(((700, 46), (560, 40))):
                rect = pygame.Rect(0, 0, rw, rw * 0.17)
                rect.center = (cx, cy)
                pygame.draw.ellipse(room, (shade,) * 3, rect, 2)
            # light slats on the back wall
            for i in range(9):
                x = 80 + i * 74
                pygame.draw.polygon(room, (14, 14, 14), [(x, 80), (x + 26, 80), (x + 16, hz - 70), (x - 10, hz - 70)])
            try:
                room = room.convert()
            except pygame.error:
                pass
            self._room = room
        return self._room

    def garage(self, build, view, slot_i, preview, owned, credits, now, dt, draw_car, crumb="MENU"):
        k = self.kit
        s = k.screen
        s.blit(self._showroom(), (0, 0))
        draw_car(preview, (420, 512))
        self.header(crumb, "GARAGE")
        k.text("CREDITS", (W - 72, 44), "tiny", GREY, anchor="topright", spacing=4)
        k.text(G.short_num(credits), (W - 72, 62), "num_m", WHITE, anchor="topright", mono=True)

        # under the car: what you're looking at
        same = preview == build
        k.text("YOUR CAR" if same else "PREVIEW", (76, 590), "tiny", GREY, spacing=5)
        k.text(G.label(preview), (76, 610), "h3", WHITE, spacing=2)

        x0, pw = W - 500, 428
        for i, slot in enumerate(G.SLOTS):
            part = view[slot] if i == slot_i else build[slot]
            info = G.PARTS[slot][part]
            on = i == slot_i
            r = pygame.Rect(x0, 118 + i * 70, pw, 60)
            if on:
                k.slant(r, WHITE, skew=16)
                k.stripes(r, skew=16, count=2)
            else:
                k.slant(r, (0, 0, 0), alpha=160, skew=16)
                k.slant(r, edge=(80, 80, 80), skew=16)
            fg = BLACK if on else WHITE
            sub = (80, 80, 80) if on else GREY
            tx = r.x + (66 if on else 30)
            k.text(G.SLOT_NAMES[slot], (tx, r.y + 12), "tiny", sub, spacing=4)
            kick = self.value_kick.get("garage") if on else None
            off = 0
            if kick and now - kick[0] < 0.18:
                off = (1 - (now - kick[0]) / 0.18) * 14 * kick[1]
            nr = k.text(part, (tx + off, r.y + 38), "h3", fg, anchor="midleft", spacing=3)
            if on:
                k.triangle((nr.right + 16, r.y + 38), 6, "right", BLACK)
                k.triangle((tx - 18 + 4, r.y + 38), 6, "left", BLACK)
            # status chip
            if part == build[slot]:
                chip, filled = "FITTED", True
            elif part in owned[slot]:
                chip, filled = "OWNED", False
            else:
                chip, filled = G.fmt_cr(info["price"]), False
            cw = k.size(chip, "tiny", spacing=3)[0] + 30
            cr = pygame.Rect(r.right - cw - 26, r.centery - 12, cw, 24)
            poor = not filled and part not in owned[slot] and credits < info["price"]
            ccol = (120, 120, 120) if poor and not on else fg
            if filled:
                k.slant(cr, fg, skew=7)
                k.text(chip, cr.center, "tiny", WHITE if on else BLACK, anchor="center", spacing=3)
            else:
                k.slant(cr, edge=ccol, skew=7)
                k.text(chip, cr.center, "tiny", ccol, anchor="center", spacing=3)

        slot = G.SLOTS[slot_i]
        info = G.PARTS[slot][view[slot]]
        k.text(info["desc"], (x0 + 8, 410), "tiny", (210, 210, 210), spacing=2)
        dkg = info["kg"] - G.PARTS[slot][build[slot]]["kg"]
        if dkg:
            k.text(f"{dkg:+d} KG", (x0 + pw, 410), "tiny", GREY, anchor="topright", spacing=2)

        # stats: white = your car; brighter extension = gain, outline = loss
        now_st = dict(G.stats(build))
        new_st = G.stats(preview)
        bx, bw = x0 + 150, pw - 150
        y = 450
        for name, val in new_st:
            cur = now_st[name]
            k.text(name, (x0 + 8, y + 5), "tiny", GREY, anchor="midleft", spacing=3)
            pygame.draw.rect(s, (48, 48, 48), (bx, y, bw, 10))
            lo, hi = min(cur, val), max(cur, val)
            pygame.draw.rect(s, (215, 215, 215), (bx, y, int(bw * lo / 10), 10))
            if val > cur + 0.05:
                pygame.draw.rect(s, WHITE, (bx + int(bw * lo / 10), y - 2, max(2, int(bw * (hi - lo) / 10)), 14))
            elif val < cur - 0.05:
                pygame.draw.rect(s, (215, 215, 215), (bx + int(bw * lo / 10), y, max(2, int(bw * (hi - lo) / 10)), 10), 1)
            y += 30
        # weight against the limit
        kg_now, kg_new = G.weight(build), G.weight(preview)
        y += 8
        k.text("WEIGHT", (x0 + 8, y + 5), "tiny", GREY, anchor="midleft", spacing=3)
        over = kg_new > G.WEIGHT_LIMIT
        txt = f"{kg_new:,} / {G.WEIGHT_LIMIT:,} KG"
        k.text("OVER LIMIT" if over else txt, (x0 + pw, y - 16), "tiny", WHITE if over else GREY,
               anchor="topright", spacing=3)
        scale = bw / (G.WEIGHT_LIMIT * 1.1)
        pygame.draw.rect(s, (48, 48, 48), (bx, y, bw, 10))
        pygame.draw.rect(s, (215, 215, 215), (bx, y, int(min(kg_new, G.WEIGHT_LIMIT) * scale), 10))
        if over:
            lx = bx + int(G.WEIGHT_LIMIT * scale)
            for j in range(0, int((kg_new - G.WEIGHT_LIMIT) * scale), 5):
                pygame.draw.line(s, WHITE, (lx + j, y + 10), (lx + j + 4, y), 2)
        elif kg_new != kg_now:
            mx = bx + int(kg_now * scale)
            pygame.draw.line(s, WHITE, (mx, y - 4), (mx, y + 14), 1)
        lim = bx + int(G.WEIGHT_LIMIT * scale)
        pygame.draw.line(s, WHITE, (lim, y - 6), (lim, y + 16), 2)

        part = view[slot]
        act = "FIT" if part in owned[slot] else "BUY"
        self.hints([("nav", "PART"), ("change", "BROWSE"), ("confirm", act), ("back", "BACK")])

    # ----------------------------------------------------------- achievements / tutorial
    def achievements(self, items, got, since):
        k = self.kit
        y = self.header("MENU", "ACHIEVEMENTS")
        k.text(f"{len(got)} / {len(items)}", (W - 72, 62), "num_m", WHITE, anchor="topright", mono=True)
        k.text("UNLOCKED", (W - 72, 44), "tiny", GREY, anchor="topright", spacing=4)
        cols, cw, ch, gx, gy = 3, 368, 56, 22, 7
        x0 = (W - (cols * cw + (cols - 1) * gx)) / 2
        for i, (aid, title, desc) in enumerate(items):
            a = ease_out((since - 0.05 - i * 0.025) / 0.3)
            if a <= 0:
                continue
            r = pygame.Rect(x0 + (i % cols) * (cw + gx), 134 + (i // cols) * (ch + gy) + (1 - a) * 20, cw, ch)
            have = aid in got
            if have:
                k.slant(r, WHITE, skew=14)
            else:
                k.slant(r, (0, 0, 0), alpha=150, skew=14)
                k.slant(r, edge=(70, 70, 70), skew=14)
            fg = BLACK if have else (130, 130, 130)
            mark = pygame.Rect(r.x + 24, r.centery - 14, 28, 28)
            if have:
                pygame.draw.lines(k.screen, BLACK, False, [(mark.x + 5, mark.centery), (mark.x + 12, mark.bottom - 6),
                                                          (mark.right - 3, mark.y + 5)], 4)
            else:                             # padlock
                body = pygame.Rect(mark.x + 4, mark.centery - 2, 20, 15)
                pygame.draw.rect(k.screen, fg, body, border_radius=2)
                pygame.draw.arc(k.screen, fg, (mark.x + 7, mark.y + 1, 14, 18), 0, math.pi, 3)
            k.text(title, (r.x + 64, r.y + 19), "body", fg, anchor="midleft", spacing=2)
            k.text(desc, (r.x + 64, r.y + 40), "tiny", (70, 70, 70) if have else (110, 110, 110),
                   anchor="midleft", spacing=1)
        self.hints([("back", "BACK")])

    def tutorial_card(self, step, total, before, action, after, goal):
        """Coach card: the instruction with the right key/button glyph, and the goal."""
        k = self.kit
        parts_w = k.size(before, "label", spacing=4)[0] + (k.prompt_width(action) + 20 if action else 0) \
            + (k.size(after, "label", spacing=4)[0] if after else 0)
        r = pygame.Rect(0, 0, max(520, parts_w + 90), 92)
        r.midtop = (W / 2, 104)
        k.slant(r, WHITE, skew=18)
        k.stripes(r, skew=18 * 0.5)
        k.text(f"STEP {step + 1} / {total}", (r.x + 56, r.y + 18), "tiny", (90, 90, 90), anchor="midleft", spacing=4)
        x = r.centerx - parts_w / 2 + 10
        y = r.y + 46
        bw = k.text(before, (x, y), "label", BLACK, anchor="midleft", spacing=4)
        x = bw.right + 10
        if action:
            x = k.prompt(action, x, y - 14) + 10
        if after:
            k.text(after, (x, y), "label", BLACK, anchor="midleft", spacing=4)
        k.text(goal, (r.centerx + 10, r.bottom - 16), "tiny", (80, 80, 80), anchor="center", spacing=3)

    # ----------------------------------------------------------- race intro
    def race_intro(self, info, t, total):
        """Before the lights: cinematic bars, the event card, and how to skip."""
        k = self.kit
        s = k.screen
        a = ease_out(t / 0.4) * clamp((total - t) / 0.35, 0, 1)
        bar = int(64 * a)
        if bar > 0:
            s.fill(BLACK, (0, 0, W, bar))
            s.fill(BLACK, (0, H - bar, W, bar))
        if not info:
            return
        title, sub = info
        ca = ease_out((t - 0.25) / 0.45) * clamp((total - t) / 0.3, 0, 1)
        if ca <= 0:
            return
        tw = max(k.size(title, "h1", spacing=8)[0], k.size(sub, "label", spacing=5)[0]) + 120
        r = pygame.Rect(0, 0, tw, 118)
        r.bottomleft = (60 - (1 - ca) * (tw + 80), H - 100)
        k.slant(r, WHITE, skew=26)
        k.stripes(r, skew=13, count=3)
        k.text(title, (r.x + 82, r.y + 50), "h1", BLACK, anchor="midleft", spacing=8)
        k.text(sub, (r.x + 86, r.y + 96), "label", (60, 60, 60), anchor="midleft", spacing=5)
        if t > 0.6:
            k.hints([("confirm", "SKIP")], W - 160, H - 48)

    # ----------------------------------------------------------- replay
    def replay_hud(self, order, focus, cam_name, t, length, speed, playing, now):
        """Broadcast-style replay overlay: REPLAY chip, standings, timeline and controls."""
        k = self.kit
        s = k.screen
        chip = pygame.Rect(26, 26, 132, 34)
        k.slant(chip, WHITE, skew=10)
        if (now * 1.6) % 1 < 0.7:
            pygame.draw.circle(s, BLACK, (chip.x + 22, chip.centery), 5)
        k.text("REPLAY", (chip.centerx + 8, chip.centery), "label", BLACK, anchor="center", spacing=4)
        cams = {"TV": "TV CAMERA", "CHASE": "CHASE CAM", "HELI": "HELICOPTER", "BUMPER": "BUMPER CAM",
                "ORBIT": "ORBIT"}
        k.text(cams.get(cam_name, cam_name), (chip.right + 14, chip.centery), "tiny", WHITE,
               anchor="midleft", spacing=4, shadow=True)
        # standings at this moment, the car you're watching highlighted
        y = chip.bottom + 14
        for i, c in enumerate(order):
            r = pygame.Rect(26, y + i * 26, 220, 24)
            me = c is focus
            if me:
                pygame.draw.rect(s, WHITE, r)
            else:
                k.panel(r, alpha=130, border=0, radius=0)
            col = BLACK if me else (225, 225, 225)
            k.text(str(i + 1), (r.x + 16, r.centery), "label", col, anchor="center")
            k.text(c.name, (r.x + 36, r.centery), "label", col, anchor="midleft", spacing=2)
        # timeline
        bar = pygame.Rect(76, H - 104, W - 152, 6)
        pygame.draw.rect(s, (60, 60, 60), bar)
        pygame.draw.rect(s, WHITE, (bar.x, bar.y, int(bar.w * t / max(length, 1e-6)), bar.h))
        pygame.draw.circle(s, WHITE, (bar.x + int(bar.w * t / max(length, 1e-6)), bar.centery), 8)
        k.text(f"{fmt(t)}  /  {fmt(length)}", (bar.x, bar.y - 12), "label", WHITE, anchor="bottomleft",
               mono=True, shadow=True)
        if not playing:
            state = "PAUSED"
        elif speed < 0:
            state = f"REWIND {abs(speed):g}x"
        elif speed < 1:
            state = f"SLOW-MO {speed:g}x"
        elif speed > 1:
            state = f"FAST {speed:g}x"
        else:
            state = "PLAYING"
        k.text(state, (bar.right, bar.y - 12), "label", WHITE, anchor="bottomright", spacing=4, shadow=True)
        k.text(f"WATCHING  {focus.name}", (W / 2, bar.y - 12), "label", (210, 210, 210), anchor="midbottom",
               spacing=4, shadow=True)
        self.hints([("confirm", "PLAY / PAUSE"), ("nav", "SPEED"), ("hsel", "CAR"), ("reset", "CAMERA"),
                    ("back", "EXIT")])

    # ----------------------------------------------------------- dialog / pause / results
    def dialog(self, title, sub, options, sel, since):
        k = self.kit
        a = ease_out(since / 0.2)
        k.darken(150 * a)
        card = pygame.Rect(0, 0, max(580, k.size(sub, "tiny", spacing=2)[0] + 90), 236)
        card.center = (W / 2, H / 2 + (1 - a) * 24)
        k.panel(card, alpha=230, border=110, radius=10)
        k.text(title, (card.centerx, card.y + 34), "h3", WHITE, anchor="midtop", spacing=4)
        k.text(sub, (card.centerx, card.y + 84), "tiny", GREY, anchor="midtop", spacing=2)
        bw = 210
        for i, opt in enumerate(options):
            r = pygame.Rect(0, 0, bw, 46)
            r.center = (card.centerx + (i - (len(options) - 1) / 2) * (bw + 22), card.bottom - 56)
            k.button(r, opt, i == sel)
        k.hints([("hsel", "SELECT"), ("confirm", "CONFIRM"), ("back", "CANCEL")], W / 2, H - 48)

    def pause(self, items, sel, race, info, now, dt):
        k = self.kit
        card = pygame.Rect(0, 0, 470, 150 + len(items) * 56)
        card.center = (W / 2, H / 2)
        k.panel(card, alpha=200, border=90, radius=10)
        k.text("PAUSED", (card.centerx, card.y + 28), "h2", WHITE, anchor="midtop", spacing=8)
        k.text(info, (card.centerx, card.y + 100), "tiny", GREY, anchor="midtop", spacing=2)
        y0 = card.y + 140
        for i, item in enumerate(items):
            r = pygame.Rect(0, 0, 330, 44)
            r.center = (card.centerx + (8 if i == sel else 0), y0 + i * 56 + 22)
            k.button(r, item, i == sel)
        self.hints([("nav", "SELECT"), ("confirm", "CONFIRM"), ("pause", "RESUME")])

    def results(self, race, sel, items, since, ordinal, points=None, title_sub=None, order=None,
                reward=None, title=None):
        k = self.kit
        order = order or race.standings()
        pos = order.index(race.player) + 1
        win = pos == 1
        a = ease_out(since / 0.5)
        title = title or ("VICTORY" if win else f"{ordinal(pos)} PLACE")
        k.text(title, (W / 2, 56 - (1 - a) * 30), "h1", WHITE, anchor="midtop", spacing=10,
               alpha=int(255 * a))
        sub = title_sub or ("YOU BEAT THE BOTS" if win else "THE BOTS GOT YOU THIS TIME")
        k.text(sub, (W / 2, 160), "label", GREY, anchor="midtop", spacing=6, alpha=int(255 * a))

        tw = 820 if points else 760
        x0 = W / 2 - tw / 2
        y = 210
        cols = [(x0 + 30, "POS"), (x0 + 118, "DRIVER"), (x0 + 338, "TIME"), (x0 + 528, "BEST LAP")]
        if points:
            cols.append((x0 + tw - 30, "PTS"))
        for i, (x, h) in enumerate(cols):
            k.text(h, (x, y), "tiny", GREY, spacing=4, anchor="topright" if h == "PTS" else "topleft")
        y += 26
        fastest = min((c.best_lap for c in order if c.best_lap), default=None)
        leader_t = order[0].finish_time
        for i, car in enumerate(order):
            ra = ease_out((since - 0.25 - i * 0.07) / 0.35)
            if ra <= 0:
                continue
            ry = y + i * 46
            slide = (1 - ra) * 60
            row = pygame.Rect(x0 + slide, ry, tw, 40)
            me = car.is_player
            if me:
                k.slant(row, WHITE)
                k.stripes(row)
            else:
                k.slant(row, (0, 0, 0), alpha=150)
                k.slant(row, edge=(70, 70, 70))
            col = BLACK if me else WHITE
            if car.finish_time is None:
                tval = "RACING"
            elif car is order[0]:
                tval = fmt(car.finish_time)
            else:
                tval = f"+{car.finish_time - leader_t:.3f}"
            k.text(ordinal(i + 1), (cols[0][0] + slide + (14 if me else 0), row.centery), "body", col,
                   anchor="midleft")
            k.text(car.name, (cols[1][0] + slide, row.centery), "body", col, anchor="midleft", spacing=2)
            k.text(tval, (cols[2][0] + slide, row.centery), "num_s", col, anchor="midleft", mono=True)
            k.text(fmt(car.best_lap), (cols[3][0] + slide, row.centery), "num_s", col, anchor="midleft", mono=True)
            if fastest and car.best_lap == fastest:
                tag = pygame.Rect(0, 0, 38, 20)
                tag.midleft = (cols[3][0] + 118 + slide, row.centery)
                k.slant(tag, BLACK if me else WHITE, skew=6)
                k.text("FL", tag.center, "tiny", WHITE if me else BLACK, anchor="center")
            if points:
                k.text(f"+{points.get(car.name, 0)}", (cols[4][0] + slide, row.centery), "num_s", col,
                       anchor="midright")

        by = min(H - 130, y + len(order) * 46 + 30)
        if reward:
            ra = ease_out((since - 0.6) / 0.4)
            k.text(reward, (W / 2, by - 6), "label", WHITE, anchor="midtop", spacing=4, alpha=int(255 * ra))
            by += 30
        bw = 250
        for i, item in enumerate(items):
            r = pygame.Rect(0, 0, bw, 48)
            r.center = (W / 2 + (i - (len(items) - 1) / 2) * (bw + 24), by + 24)
            k.button(r, item, i == sel)
        self.hints(([("hsel", "SELECT")] if len(items) > 1 else []) + [("confirm", "CONFIRM")])

    def splash(self, alpha, frac=0.0):
        k = self.kit
        k.screen.fill(BLACK)
        r = self.logo(W / 2, H / 2 - 40, anchor="center", alpha=alpha, sub=None)
        k.text("LOADING", (W / 2, r.bottom + 34), "tiny", GREY, anchor="midtop", spacing=8,
               alpha=alpha)
        bar = pygame.Rect(0, 0, 240, 4)
        bar.midtop = (W / 2, r.bottom + 62)
        if alpha >= 255:
            pygame.draw.rect(k.screen, (50, 50, 50), bar)
            pygame.draw.rect(k.screen, WHITE, (bar.x, bar.y, int(bar.w * clamp(frac, 0, 1)), bar.h))

    def toast(self, title, sub, age):
        """Small slanted notice above the hint bar (controller plugged in, etc.)."""
        k = self.kit
        a = ease_out(age / 0.25) * clamp((3.0 - age) / 0.4, 0, 1)
        if a <= 0:
            return
        w = max(k.size(title, "label", spacing=4)[0], k.size(sub, "tiny", spacing=2)[0]) + 70
        r = pygame.Rect(0, 0, w, 50)
        r.midbottom = (W / 2, H - 66 + (1 - a) * 40)     # slides up above the hint bar
        k.slant(r, WHITE)
        k.stripes(r)
        k.text(title, (r.centerx + 8, r.y + 16), "label", BLACK, anchor="center", spacing=4)
        k.text(sub, (r.centerx + 8, r.y + 35), "tiny", (60, 60, 60), anchor="center", spacing=2)


def ordinal_short(n):
    return {1: "1ST", 2: "2ND", 3: "3RD"}.get(n, f"{n}TH")
