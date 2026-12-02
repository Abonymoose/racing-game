"""Cars: three bodies, three engines and four tyre compounds, a weight limit, the stats
they add up to, and the credit economy that pays for them.

Every part is a trade-off: the stronger engines and the GT body are heavy, and the whole
car must stay under WEIGHT_LIMIT, so the best of everything is never legal.
The baseline car (COUPE + V6 + MEDIUM) drives exactly like the original car.
"""
import random

WEIGHT_LIMIT = 1330          # kg

#   kg: weight   top: top-speed factor   grip: cornering grip   steer: turn-in agility
BODIES = {
    "ROADSTER": dict(kg=700, top=0.94, grip=1.03, steer=1.2, price=5000, length=0.87,
                     desc="OPEN-TOP AND FEATHER-LIGHT. PURE HANDLING."),
    "SPRINT": dict(kg=760, top=0.95, grip=0.98, steer=1.14, price=4000, length=0.85,
                   desc="SHORT AND LIGHT. TURNS IN LIKE A KART."),
    "RALLY": dict(kg=840, top=0.96, grip=1.0, steer=1.1, price=5500, length=0.9, loose=1.3,
                  desc="BUILT FOR GRAVEL AND SNOW: KEEPS ITS GRIP ON LOOSE GROUND."),
    "COUPE": dict(kg=930, top=1.00, grip=1.00, steer=1.00, price=0, length=1.0,
                  desc="THE ALL-ROUNDER. NO WEAK SPOTS."),
    "PROTO": dict(kg=980, top=1.08, grip=1.15, steer=1.0, price=16000, length=1.2,
                  desc="A LE MANS PROTOTYPE. THE MOST GRIP MONEY CAN BUY."),
    "SUPER": dict(kg=1010, top=1.09, grip=1.06, steer=0.98, price=12000, length=1.1,
                  desc="A MID-ENGINED WEDGE. FAST EVERYWHERE."),
    "MUSCLE": dict(kg=1000, top=1.07, grip=0.95, steer=0.86, price=7000, length=1.1,
                   desc="A LONG HOOD WITH ROOM FOR A V8. BRUTAL IN A STRAIGHT LINE."),
    "GT": dict(kg=1090, top=1.06, grip=1.07, steer=0.90, price=8000, length=1.15,
               desc="LONG, LOW AND PLANTED. FAST, BUT HEAVY."),
}
#   power: acceleration (and a little top speed)
ENGINES = {
    "ROTARY": dict(kg=110, power=0.99, price=4000, desc="TINY, LIGHT AND SCREAMING. REVS FOREVER."),
    "I4": dict(kg=120, power=0.93, price=1500, desc="LIGHT AND REVVY. FOUR CYLINDERS."),
    "TURBO I4": dict(kg=145, power=1.07, price=3500, turbo=True,
                     desc="LAZY OFF THE LINE, THEN THE BOOST HITS. LISTEN FOR THE BLOW-OFF."),
    "FLAT 6": dict(kg=185, power=1.04, price=3000, desc="A BOXER SIX: LOW, BALANCED AND GROWLY."),
    "V6": dict(kg=200, power=1.00, price=0, desc="SMOOTH, STRONG MID-RANGE."),
    "ELECTRIC": dict(kg=250, power=1.12, price=8000, electric=True, top=0.97,
                     desc="INSTANT TORQUE, ONE GEAR, AND A RISING WHINE INSTEAD OF A ROAR."),
    "V8": dict(kg=280, power=1.16, price=6500, desc="BIG TORQUE, BIG SOUND, BIG WEIGHT."),
    "V10": dict(kg=300, power=1.22, price=9000, desc="A HIGH-REVVING SCREAM. HEAVY."),
    "V12": dict(kg=330, power=1.27, price=12000, desc="TWELVE CYLINDERS. ONLY FITS THE LIGHTEST BODIES."),
}
#   slide: how easily the car lets go and how long it holds a drift
TYRES = {
    "SOFT": dict(kg=46, grip=1.10, top=0.98, slide=1.0, price=1500, desc="MOST GRIP. A LITTLE DRAG."),
    "MEDIUM": dict(kg=40, grip=1.00, top=1.00, slide=1.0, price=0, desc="THE BALANCED COMPOUND."),
    "HARD": dict(kg=36, grip=0.91, top=1.025, slide=1.0, price=1200, desc="LESS GRIP, MORE TOP SPEED."),
    "DRIFT": dict(kg=38, grip=0.93, top=1.00, slide=1.3, price=1800,
                  desc="LETS GO EARLY. SLIDES KEEP THEIR SPEED."),
}
#   cosmetic: black-on-white for you, light-on-dark for the bots
LIVERIES = {
    "PLAIN": dict(kg=0, price=0, desc="CLEAN. NOTHING TO HIDE."),
    "STRIPE": dict(kg=0, price=600, desc="ONE WIDE STRIPE, NOSE TO TAIL."),
    "TWIN": dict(kg=0, price=700, desc="TWIN RACING STRIPES."),
    "ROUNDEL": dict(kg=0, price=400, desc="A RACE-NUMBER ROUNDEL ON EACH DOOR."),
    "CHECKER": dict(kg=0, price=900, desc="A CHEQUERED ROOF."),
    "PINSTRIPE": dict(kg=0, price=300, desc="TWO FINE LINES, NOSE TO TAIL."),
    "SIDE STRIPE": dict(kg=0, price=500, desc="A STRIPE DOWN EACH FLANK."),
    "SASH": dict(kg=0, price=650, desc="A DIAGONAL SASH ACROSS THE DOORS."),
    "HOOD": dict(kg=0, price=400, desc="A BLACKED-OUT BONNET."),
    "TWO-TONE": dict(kg=0, price=800, desc="DARK ROOF AND DECK OVER A WHITE BODY."),
    "HOOPS": dict(kg=0, price=750, desc="TWO BANDS ROUND THE BODY."),
    "ARROW": dict(kg=0, price=550, desc="A CHEVRON ON THE BONNET."),
    "FLAG": dict(kg=0, price=1000, desc="A CHEQUERED FLAG ACROSS THE BONNET."),
}
PARTS = {"body": BODIES, "engine": ENGINES, "tyres": TYRES, "livery": LIVERIES}
SLOTS = ("body", "engine", "tyres", "livery")
SLOT_NAMES = {"body": "BODY", "engine": "ENGINE", "tyres": "TYRES", "livery": "LIVERY"}
STARTER = {"body": "COUPE", "engine": "V6", "tyres": "MEDIUM", "livery": "PLAIN"}
BASE_KG = sum(PARTS[s][STARTER[s]]["kg"] for s in SLOTS)


def migrate(build):
    """Builds saved before liveries existed get the plain one."""
    if isinstance(build, dict) and "livery" not in build:
        build["livery"] = "PLAIN"
    return build

# shown as 0-10 bars: (stat, spec key, value at 0, value at 10)
STAT_RANGES = [("TOP SPEED", "top", 0.90, 1.14), ("ACCELERATION", "accel", 0.82, 1.34),
               ("GRIP", "grip", 0.85, 1.26), ("HANDLING", "steer", 0.84, 1.36)]

# credits for finishing positions (before event multipliers)
PAYOUT = [1000, 700, 500, 350, 250, 150]
TITLE_BONUS = [3000, 1500, 800]
RECORD_BONUS = 200
START_CREDITS = 3000
DIFFICULTY_PAY = {"EASY": 0.7, "MEDIUM": 1.0, "HARD": 1.35}


def weight(build):
    return sum(PARTS[s][build[s]]["kg"] for s in SLOTS)


def legal(build):
    return weight(build) <= WEIGHT_LIMIT


def spec(build):
    """Physics multipliers for a build (1.0 = the original car)."""
    b, e, t = BODIES[build["body"]], ENGINES[build["engine"]], TYRES[build["tyres"]]
    lighter = BASE_KG / weight(build)
    return {
        "top": b["top"] * t["top"] * e["power"] ** 0.25 * e.get("top", 1.0),
        "accel": e["power"] * lighter ** 0.7,
        "grip": b["grip"] * t["grip"] * lighter ** 0.12,
        "steer": b["steer"] * lighter ** 0.35,
        "brake": t["grip"] ** 0.5 * lighter ** 0.3,
        "slide": t["slide"],
        "length": b["length"],
        "loose": b.get("loose", 1.0),          # extra grip on gravel and snow (rally)
        "turbo": e.get("turbo", False),
        "electric": e.get("electric", False),
    }


def stats(build):
    """[(name, 2..10)] for the stat bars (the weakest car still shows a little bar)."""
    sp = spec(build)
    out = []
    for name, key, lo, hi in STAT_RANGES:
        out.append((name, max(1.0, min(10.0, 2 + (sp[key] - lo) / (hi - lo) * 8))))
    return out


def label(build):
    return f"{build['body']}  ·  {build['engine']}  ·  {build['tyres']}"


def random_build(rng=random):
    """A random legal build for a bot (bots race on soft, medium or hard compounds)."""
    while True:
        b = {s: rng.choice([p for p in PARTS[s] if p != "DRIFT"]) for s in SLOTS}
        if legal(b):
            return b


def valid_build(b):
    return isinstance(b, dict) and all(b.get(s) in PARTS[s] for s in SLOTS) and legal(b)


def reward(pos, kind, laps, bots, difficulty):
    """Credits for finishing `pos` (1-based)."""
    base = PAYOUT[pos - 1] if pos <= len(PAYOUT) else 100
    mult = DIFFICULTY_PAY.get(difficulty, 1.0)
    mult *= 0.6 + 0.4 * bots / 5                       # bigger grids pay more
    mult *= max(0.5, min(2.5, laps / 3)) ** 0.6         # and longer races
    mult *= {"champ": 1.25, "daily": 1.5}.get(kind, 1.0)
    return int(round(base * mult / 10) * 10)


def short_num(n):
    """12,400 / 1.2M / 99.9B: keeps big balances inside their boxes."""
    for div, suffix in ((1e9, "B"), (1e6, "M")):
        if abs(n) >= div:
            return f"{n / div:.1f}{suffix}"
    return f"{n:,}"


def fmt_cr(n):
    return f"{short_num(n)} CR"


if __name__ == "__main__":     # python garage.py -> every legal build and its stats
    rows = []
    for bo in BODIES:
        for en in ENGINES:
            for ty in TYRES:
                b = {"body": bo, "engine": en, "tyres": ty}
                sp = spec(b)
                rows.append((label(b), weight(b), legal(b), sp))
    for name, kg, ok, sp in rows:
        print(f"{name:28s} {kg:5d} kg {'   ' if ok else 'OVER'}  top {sp['top']:.3f}  acc {sp['accel']:.3f}"
              f"  grip {sp['grip']:.3f}  steer {sp['steer']:.3f}")
