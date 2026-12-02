"""Shared constants and small helpers."""
import math

W, H = 1280, 720
FPS = 60
FOCAL = W * 0.72
NEAR = 0.5

SEG_LEN = 4.0

MAX_SPEED = 72.0     # units/s (HUD shows x3 as km/h)
ACCEL = 34.0
BRAKE = 70.0
STEER_RATE = 2.4     # rad/s at low speed

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GREY = (150, 150, 150)
DIM = (90, 90, 90)
RED = (230, 30, 30)      # start lights only
GREEN = (40, 230, 90)    # start lights only


def _g(v):
    return (v, v, v)


# Surfaces / themes. Colours stay greyscale; grip/accel scale the car physics.
# Everything fades into `haze` towards the horizon (sky gradient, ground, fog).
THEMES = {
    "ASPHALT": dict(
        desc="DUSK CIRCUIT. FULL GRIP.",
        sky_top=_g(4), haze=_g(46), ground=_g(15), shoulder=(_g(21), _g(15)),
        road=_g(38), road_alt=_g(42), curb_a=_g(232), curb_b=_g(28), line=_g(205), dash=_g(150),
        mount_far=_g(30), mount_near=_g(20), mount_line=_g(92), skid=_g(18), shadow=_g(6),
        fog_start=120.0, fog_end=340.0, sun="striped", stars=False, clouds=True,
        flora="mixed", tree_fill=_g(9), tree_line=_g(78), barrier=(_g(235), _g(25)),
        struct_fill=_g(26), struct_line=_g(130), lamps=False,
        smoke=_g(175), dust=False, snow=False, night=False,
        grip=1.0, accel=1.0, road_noise=0.25,
    ),
    "SNOW": dict(
        desc="PACKED SNOW. LOW GRIP, LONG SLIDES.",
        sky_top=_g(150), haze=_g(214), ground=_g(238), shoulder=(_g(247), _g(238)),
        road=_g(146), road_alt=_g(152), curb_a=_g(252), curb_b=_g(70), line=_g(250), dash=_g(225),
        mount_far=_g(196), mount_near=_g(182), mount_line=_g(150), skid=_g(110), shadow=_g(190),
        fog_start=80.0, fog_end=300.0, sun=None, stars=False, clouds=False,
        flora="pine_snow", tree_fill=_g(58), tree_line=_g(35), barrier=(_g(250), _g(60)),
        struct_fill=_g(120), struct_line=_g(60), lamps=False,
        smoke=_g(255), dust=False, snow=True, night=False,
        grip=0.55, accel=0.85, road_noise=0.35,
    ),
    "DIRT": dict(
        desc="LOOSE GRAVEL. THROW IT SIDEWAYS.",
        sky_top=_g(34), haze=_g(104), ground=_g(66), shoulder=(_g(76), _g(66)),
        road=_g(104), road_alt=_g(110), curb_a=_g(84), curb_b=_g(92), line=None, dash=None,
        mount_far=_g(78), mount_near=_g(58), mount_line=_g(128), skid=_g(78), shadow=_g(42),
        fog_start=100.0, fog_end=320.0, sun="hazy", stars=False, clouds=True,
        flora="rock", tree_fill=_g(48), tree_line=_g(130), barrier=(_g(150), _g(118)),
        struct_fill=_g(60), struct_line=_g(140), lamps=False,
        smoke=_g(150), dust=True, snow=False, night=False,
        grip=0.68, accel=0.93, road_noise=0.6,
    ),
    "RAIN": dict(
        desc="WET TARMAC. LESS GRIP, SPRAY EVERYWHERE.",
        sky_top=_g(46), haze=_g(118), ground=_g(56), shoulder=(_g(62), _g(56)),
        road=_g(44), road_alt=_g(48), curb_a=_g(205), curb_b=_g(62), line=_g(190), dash=_g(145),
        mount_far=_g(92), mount_near=_g(76), mount_line=_g(128), skid=_g(38), shadow=_g(30),
        fog_start=55.0, fog_end=250.0, sun=None, stars=False, clouds=True,
        flora="mixed", tree_fill=_g(36), tree_line=_g(104), barrier=(_g(225), _g(52)),
        struct_fill=_g(52), struct_line=_g(135), lamps=False,
        smoke=_g(205), dust=False, snow=False, night=False, rain=True,
        grip=0.78, accel=0.95, road_noise=0.3,
    ),
    "NIGHT": dict(
        desc="FLOODLIGHTS AND HEADLIGHTS. NOTHING ELSE.",
        sky_top=_g(0), haze=_g(9), ground=_g(0), shoulder=(_g(6), _g(0)),
        road=_g(30), road_alt=_g(33), curb_a=_g(210), curb_b=_g(32), line=_g(190), dash=_g(130),
        mount_far=_g(8), mount_near=_g(4), mount_line=_g(34), skid=_g(12), shadow=_g(0),
        fog_start=30.0, fog_end=190.0, sun="moon", stars=True, clouds=False,
        flora="mixed", tree_fill=_g(2), tree_line=_g(30), barrier=(_g(200), _g(20)),
        struct_fill=_g(10), struct_line=_g(70), lamps=True,
        smoke=_g(110), dust=False, snow=False, night=True,
        grip=1.0, accel=1.0, road_noise=0.25,
    ),
}

THEMES["DAY"] = dict(
    desc="BRIGHT SUN. FULL GRIP.",
    sky_top=_g(132), haze=_g(226), ground=_g(128), shoulder=(_g(134), _g(128)),
    road=_g(84), road_alt=_g(89), curb_a=_g(250), curb_b=_g(36), line=_g(244), dash=_g(222),
    mount_far=_g(186), mount_near=_g(160), mount_line=_g(118), skid=_g(48), shadow=_g(60),
    fog_start=130.0, fog_end=360.0, sun="bright", stars=False, clouds=True, cloud=_g(246),
    flora="mixed", tree_fill=_g(46), tree_line=_g(22), barrier=(_g(250), _g(40)),
    struct_fill=_g(170), struct_line=_g(70), lamps=False,
    smoke=_g(236), dust=False, snow=False, night=False,
    grip=1.0, accel=1.0, road_noise=0.25,
)

def blend_theme(a, b, u):
    """A theme part way from a to b (0..1): colours and numbers blend, switches flip halfway.
    precip_rain / precip_snow say how hard it's raining or snowing (0..1)."""
    out = {}
    for k in set(a) | set(b):
        va, vb = a.get(k), b.get(k)
        if va is None or vb is None:
            out[k] = va if u < 0.5 else vb
        elif isinstance(va, bool) or isinstance(vb, bool) or isinstance(va, str):
            out[k] = va if u < 0.5 else vb
        elif isinstance(va, tuple) and len(va) == 3 and isinstance(va[0], int):
            out[k] = blend(va, vb, u)
        elif isinstance(va, tuple) and isinstance(va[0], tuple):
            out[k] = tuple(blend(x, y, u) for x, y in zip(va, vb))
        elif isinstance(va, (int, float)):
            out[k] = va + (vb - va) * u
        else:
            out[k] = va if u < 0.5 else vb
    out["precip_rain"] = (1 - u) * a.get("precip_rain", float(bool(a.get("rain")))) + \
        u * b.get("precip_rain", float(bool(b.get("rain"))))
    out["precip_snow"] = (1 - u) * a.get("precip_snow", float(bool(a.get("snow")))) + \
        u * b.get("precip_snow", float(bool(b.get("snow"))))
    out["rain"] = out["precip_rain"] > 0.05
    return out


# camera modes: (distance behind, height, pitch)
CAMERAS = {
    "CHASE": (10.5, 4.2, 0.16),
    "FAR": (17.0, 7.0, 0.22),
    "BUMPER": (-1.6, 1.3, 0.05),
    "HELI": (26.0, 16.0, 0.5),         # replays only
}

# Graphics quality presets.
#   draw      : draw-distance multiplier          lod      : distance multiplier for road detail
#   scenery   : fraction of trees/rocks kept      particles: max smoke/dust puffs
#   car_near  : distance below which cars get full detail (wheels, windows, lamps, AA edges)
#   bot_voices: bot engines that get their own sound
#   detail    : lit windows, fences, crop rows, sea glints (off on LOW)
QUALITY = {
    "LOW": dict(draw=0.6, lod=0.6, scenery=0.35, particles=60, vignette=False, stripes=False,
                crowd=False, car_near=22, bot_voices=0, bot_beams=False, snow=50, speed_lines=False,
                detail=False),
    "MEDIUM": dict(draw=0.8, lod=0.8, scenery=0.65, particles=110, vignette=False, stripes=True,
                   crowd=True, car_near=40, bot_voices=1, bot_beams=True, snow=90, speed_lines=True),
    "HIGH": dict(draw=1.0, lod=1.0, scenery=1.0, particles=170, vignette=True, stripes=True,
                 crowd=True, car_near=65, bot_voices=2, bot_beams=True, snow=120, speed_lines=True),
    "ULTRA": dict(draw=1.25, lod=1.5, scenery=1.0, particles=240, vignette=True, stripes=True,
                  crowd=True, car_near=110, bot_voices=2, bot_beams=True, snow=160, speed_lines=True,
                  beam_blur=True),
}

# difficulty: (bot top speed multiplier, corner caution - lower is braver)
DIFFICULTY = {
    "EASY": (0.86, 0.75),
    "MEDIUM": (0.95, 0.66),
    "HARD": (1.0, 0.58),
}


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def wrap_angle(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def fmt(t):
    if t is None:
        return "--"
    m, sec = divmod(max(0.0, t), 60)
    return f"{int(m)}:{sec:06.3f}"


def blend(a, b, t):
    return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t),
            int(a[2] + (b[2] - a[2]) * t))
