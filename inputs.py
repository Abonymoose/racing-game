"""Keyboard + controller input.

Controllers go through SDL's GameController API, which maps any Xbox-style pad to the
standard layout; anything it doesn't recognise falls back to a raw joystick with the
usual XInput axis/button order. Pads are polled every frame (edge-detected for menu
navigation) and can be plugged in or out at any time.

Driving layout (Xbox): RT throttle, LT brake/reverse, left stick steer (all analog),
A handbrake, Y reset / retry, Menu pause.  Menus: D-pad or left stick, A confirm,
B back, LB/RB change values, Menu confirms in menus.

Driving keys are rebindable, in three sets: SOLO (one player: arrows and WASD both work),
and P1 / P2 for two players sharing one keyboard (left and right hands).
"""
import pygame

try:
    from pygame._sdl2 import controller as sdl_ctrl
except Exception:          # pragma: no cover
    sdl_ctrl = None

STICK_DEAD = 0.14
TRIGGER_DEAD = 0.04
NAV_THRESHOLD = 0.6
REPEAT_DELAY, REPEAT_RATE = 0.38, 0.11

DRIVE_ACTIONS = ("throttle", "brake", "left", "right", "handbrake", "reset", "camera", "look")
ACTION_NAMES = {"throttle": "THROTTLE", "brake": "BRAKE / REVERSE", "left": "STEER LEFT",
                "right": "STEER RIGHT", "handbrake": "HANDBRAKE / DRIFT", "reset": "RESET / RETRY",
                "camera": "CHANGE CAMERA", "look": "LOOK BACK"}
KEY_SETS = ("solo", "p1", "p2")
DEFAULT_KEYS = {
    "solo": {"throttle": ["up", "w"], "brake": ["down", "s"], "left": ["left", "a"],
             "right": ["right", "d"], "handbrake": ["space"], "reset": ["r"], "camera": ["c"],
             "look": ["q"]},
    "p1": {"throttle": ["w"], "brake": ["s"], "left": ["a"], "right": ["d"],
           "handbrake": ["space"], "reset": ["r"], "camera": ["c"], "look": ["q"]},
    "p2": {"throttle": ["up"], "brake": ["down"], "left": ["left"], "right": ["right"],
           "handbrake": ["right ctrl"], "reset": ["right shift"], "camera": ["."], "look": ["/"]},
}
RESERVED = ("escape", "return", "p")          # menus and pause; never bound to driving


def key_label(name):
    """Short on-screen label for a key name."""
    short = {"right ctrl": "R-CTRL", "left ctrl": "L-CTRL", "right shift": "R-SHIFT",
             "left shift": "L-SHIFT", "right alt": "R-ALT", "left alt": "L-ALT", "space": "SPACE",
             "backspace": "BKSP", "return": "ENTER", "keypad enter": "KP ENTER"}
    return short.get(name, name.upper())


class KeyMap:
    """Driving key bindings: {set: {action: [key names]}}, compiled to key codes."""

    def __init__(self, data=None):
        self.names = {ks: {a: list(DEFAULT_KEYS[ks][a]) for a in DRIVE_ACTIONS} for ks in KEY_SETS}
        if isinstance(data, dict):
            for ks in KEY_SETS:
                for a in DRIVE_ACTIONS:
                    v = (data.get(ks) or {}).get(a) if isinstance(data.get(ks), dict) else None
                    if isinstance(v, list) and v and all(isinstance(n, str) and self._code(n) for n in v):
                        self.names[ks][a] = v[:2]
        self.compile()

    @staticmethod
    def _code(name):
        try:
            return pygame.key.key_code(name)
        except (ValueError, pygame.error):
            return None

    def compile(self):
        self.codes = {ks: {a: [c for c in (self._code(n) for n in names) if c]
                           for a, names in acts.items()} for ks, acts in self.names.items()}

    def bind(self, ks, action, code):
        """Set the primary key for an action; a key used elsewhere in the same set moves here."""
        name = pygame.key.name(code)
        for a in DRIVE_ACTIONS:
            if a != action and name in self.names[ks][a]:
                self.names[ks][a] = [n for n in self.names[ks][a] if n != name] or [self.names[ks][action][0]]
        self.names[ks][action] = [name]
        self.compile()

    def reset(self, ks):
        self.names[ks] = {a: list(DEFAULT_KEYS[ks][a]) for a in DRIVE_ACTIONS}
        self.compile()

    def drive(self, ks, pressed):
        """(throttle, brake, steer, handbrake) from the keyboard for one key set."""
        c = self.codes[ks]

        def on(a):
            return any(pressed[k] for k in c[a])
        return (1.0 if on("throttle") else 0.0, 1.0 if on("brake") else 0.0,
                float(on("left")) - float(on("right")), on("handbrake"))

    def is_reset(self, ks, code):
        return code in self.codes[ks]["reset"]

    def is_key(self, ks, action, code):
        return code in self.codes[ks][action]

    def held(self, ks, action, pressed):
        return any(pressed[k] for k in self.codes[ks][action])

    def label(self, ks, action):
        return "  /  ".join(key_label(n) for n in self.names[ks][action])

    def data(self):
        return {ks: {a: list(v) for a, v in acts.items()} for ks, acts in self.names.items()}


def pad_family(name):
    """Which button names to show: "ps" (DualShock / DualSense), "nintendo" or "xbox"
    (Xbox, and anything else XInput-like)."""
    n = (name or "").lower()
    if any(k in n for k in ("ps5", "ps4", "ps3", "dualsense", "dualshock", "playstation", "sony",
                            "wireless controller")):
        return "ps"
    if any(k in n for k in ("nintendo", "switch", "pro controller", "joy-con", "joycon")):
        return "nintendo"
    return "xbox"


def _norm(v):
    return max(-1.0, min(1.0, v / 32767.0))


class Pad:
    """One connected controller; read() returns a uniform state dict."""

    BUTTONS = {}

    def __init__(self, index):
        self.ctrl = None
        self.joy = None
        if sdl_ctrl is not None and sdl_ctrl.is_controller(index):
            self.ctrl = sdl_ctrl.Controller(index)
            self.name = self.ctrl.name or "Controller"
        else:
            self.joy = pygame.joystick.Joystick(index)
            self.joy.init()
            self.name = self.joy.get_name() or "Joystick"
        self.family = pad_family(self.name)
        if sdl_ctrl is not None and not Pad.BUTTONS:
            Pad.BUTTONS = {
                "a": pygame.CONTROLLER_BUTTON_A, "b": pygame.CONTROLLER_BUTTON_B,
                "x": pygame.CONTROLLER_BUTTON_X, "y": pygame.CONTROLLER_BUTTON_Y,
                "lb": pygame.CONTROLLER_BUTTON_LEFTSHOULDER, "rb": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
                "back": pygame.CONTROLLER_BUTTON_BACK, "start": pygame.CONTROLLER_BUTTON_START,
                "up": pygame.CONTROLLER_BUTTON_DPAD_UP, "down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
                "left": pygame.CONTROLLER_BUTTON_DPAD_LEFT, "right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT,
            }

    def alive(self):
        try:
            return self.ctrl.attached() if self.ctrl else self.joy.get_init()
        except pygame.error:
            return False

    def read(self):
        st = {"lx": 0.0, "ly": 0.0, "lt": 0.0, "rt": 0.0, "btn": set()}
        try:
            if self.ctrl:
                c = self.ctrl
                st["lx"] = _norm(c.get_axis(pygame.CONTROLLER_AXIS_LEFTX))
                st["ly"] = _norm(c.get_axis(pygame.CONTROLLER_AXIS_LEFTY))
                st["lt"] = max(0.0, _norm(c.get_axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT)))
                st["rt"] = max(0.0, _norm(c.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT)))
                st["btn"] = {name for name, b in self.BUTTONS.items() if c.get_button(b)}
            else:
                j = self.joy
                na, nb = j.get_numaxes(), j.get_numbuttons()
                ax = [j.get_axis(i) for i in range(na)]
                if na >= 2:
                    st["lx"], st["ly"] = ax[0], ax[1]
                if na >= 6:                       # XInput order: LT=4, RT=5 in -1..1
                    st["lt"], st["rt"] = (ax[4] + 1) / 2, (ax[5] + 1) / 2
                names = ["a", "b", "x", "y", "lb", "rb", "back", "start"]
                st["btn"] = {names[i] for i in range(min(nb, len(names))) if j.get_button(i)}
                if j.get_numhats():
                    hx, hy = j.get_hat(0)
                    if hx < 0: st["btn"].add("left")
                    if hx > 0: st["btn"].add("right")
                    if hy > 0: st["btn"].add("up")
                    if hy < 0: st["btn"].add("down")
        except pygame.error:
            pass
        return st

    def rumble(self, low, high, ms):
        try:
            (self.ctrl or self.joy).rumble(low, high, int(ms))
        except (pygame.error, AttributeError, TypeError):
            pass


class Input:
    def __init__(self):
        self.pads = []
        self.device = "kb"          # what the player touched last: drives on-screen prompts
        self.family = "xbox"        # ... and which pad: Xbox, PlayStation or Nintendo button names
        self.state = {"lx": 0.0, "ly": 0.0, "lt": 0.0, "rt": 0.0, "btn": set()}
        self.prev_btn = set()
        self.pad_states = []        # per pad, same order as self.pads
        self.pad_pressed = []       # per pad: buttons pressed this frame
        self.pad_prev = {}
        self.stick_dir = None
        self.stick_t = 0.0
        self.messages = []          # "CONTROLLER CONNECTED" etc. for the app to toast
        try:
            if not pygame.joystick.get_init():
                pygame.joystick.init()
            if sdl_ctrl is not None:
                sdl_ctrl.init()
        except pygame.error:
            pass
        self.rescan(announce=False)

    # ----------------------------------------------------------- devices
    def rescan(self, announce=True):
        before = {p.name for p in self.pads}
        pads = []
        try:
            for i in range(pygame.joystick.get_count()):
                try:
                    pads.append(Pad(i))
                except pygame.error:
                    pass
        except pygame.error:
            pass
        self.pads = pads
        if pads and not before:
            self.family = getattr(pads[0], "family", "xbox")
        after = {p.name for p in pads}
        if announce:
            for name in sorted(after - before):
                self.messages.append(("CONTROLLER CONNECTED", name.upper()))
            for name in sorted(before - after):
                self.messages.append(("CONTROLLER DISCONNECTED", name.upper()))

    def on_event(self, e):
        if e.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED):
            self.rescan()
        elif e.type == pygame.KEYDOWN:
            self.device = "kb"

    @property
    def connected(self):
        return bool(self.pads)

    # ----------------------------------------------------------- per frame
    def poll(self, dt):
        """Read pads; returns menu actions fired this frame (edge-triggered)."""
        st = {"lx": 0.0, "ly": 0.0, "lt": 0.0, "rt": 0.0, "btn": set()}
        alive = []
        self.pad_states, self.pad_pressed = [], []
        for p in self.pads:
            if not p.alive():
                continue
            alive.append(p)
            s = p.read()
            self.pad_states.append(s)
            self.pad_pressed.append(s["btn"] - self.pad_prev.get(id(p), set()))
            if self.pad_pressed[-1] or abs(s["lx"]) > 0.35 or abs(s["ly"]) > 0.35 or s["lt"] > 0.2 or s["rt"] > 0.2:
                self.family = getattr(p, "family", "xbox")
            self.pad_prev[id(p)] = set(s["btn"])
            for k in ("lx", "ly"):
                if abs(s[k]) > abs(st[k]):
                    st[k] = s[k]
            st["lt"] = max(st["lt"], s["lt"])
            st["rt"] = max(st["rt"], s["rt"])
            st["btn"] |= s["btn"]
        if len(alive) != len(self.pads):
            self.pads = alive
        self.state = st

        pressed = st["btn"] - self.prev_btn
        self.prev_btn = set(st["btn"])
        actions = []
        for b, act in (("up", "up"), ("down", "down"), ("left", "left"), ("right", "right"),
                       ("lb", "left"), ("rb", "right"), ("a", "confirm"), ("b", "back"),
                       ("start", "pause"), ("y", "reset"), ("back", "back")):
            if b in pressed:
                actions.append(act)

        # left stick navigation with auto-repeat
        d = None
        if st["ly"] < -NAV_THRESHOLD:
            d = "up"
        elif st["ly"] > NAV_THRESHOLD:
            d = "down"
        elif st["lx"] < -NAV_THRESHOLD:
            d = "left"
        elif st["lx"] > NAV_THRESHOLD:
            d = "right"
        if d != self.stick_dir:
            self.stick_dir = d
            self.stick_t = 0.0
            if d:
                actions.append(d)
        elif d:
            self.stick_t += dt
            if self.stick_t >= REPEAT_DELAY:
                self.stick_t -= REPEAT_RATE
                actions.append(d)

        if pressed or abs(st["lx"]) > 0.35 or abs(st["ly"]) > 0.35 or st["lt"] > 0.2 or st["rt"] > 0.2:
            self.device = "pad"
        return actions

    def drive(self, pad=None):
        """Analog driving inputs: (throttle, brake, steer, handbrake). pad=None merges every
        pad (one player); otherwise just that pad's index (two players)."""
        if pad is None:
            st = self.state
        elif pad < len(self.pad_states):
            st = self.pad_states[pad]
        else:
            return 0.0, 0.0, 0.0, False
        rt = st["rt"] if st["rt"] > TRIGGER_DEAD else 0.0
        lt = st["lt"] if st["lt"] > TRIGGER_DEAD else 0.0
        x = st["lx"]
        if abs(x) < STICK_DEAD:
            steer = 0.0
        else:
            # rescale past the dead zone, then a gentle curve for fine control at centre
            m = (abs(x) - STICK_DEAD) / (1 - STICK_DEAD)
            steer = -(m ** 1.4) * (1 if x > 0 else -1)      # stick left = steer left (+)
        return rt, lt, steer, "a" in st["btn"]

    def rumble(self, low, high, ms, pad=None):
        for i, p in enumerate(self.pads):
            if pad is None or i == pad:
                p.rumble(low, high, ms)

    def pressed_on(self, pad, button):
        return pad < len(self.pad_pressed) and button in self.pad_pressed[pad]
