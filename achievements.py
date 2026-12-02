"""Achievements. IDs are stable strings, so they can map 1:1 onto Steam achievements later
(Steamworks needs an app ID, so for now they unlock and show in-game)."""
import datetime

ACHIEVEMENTS = [
    ("FIRST_WIN", "FIRST WIN", "WIN A RACE."),
    ("FROM_THE_BACK", "FROM THE BACK", "WIN A RACE AGAINST FIVE BOTS."),
    ("NO_MERCY", "NO MERCY", "WIN A RACE ON HARD."),
    ("ALL_ROUNDER", "ALL-ROUNDER", "WIN ON EVERY SURFACE."),
    ("MARATHON", "MARATHON", "FINISH A 10-LAP RACE."),
    ("REGULAR", "REGULAR", "TAKE 10 PODIUMS."),
    ("CHAMPION", "CHAMPION", "WIN A CHAMPIONSHIP."),
    ("GRAND_SLAM", "GRAND SLAM", "WIN EVERY ROUND OF A CHAMPIONSHIP."),
    ("DAILY_DRIVER", "DAILY DRIVER", "WIN A DAILY RACE."),
    ("STOPWATCH", "STOPWATCH", "SET A TIME-TRIAL RECORD."),
    ("TIME_LORD", "TIME LORD", "SET A RECORD ON EVERY CIRCUIT."),
    ("COLLECTOR", "COLLECTOR", "OWN EVERY PART IN THE GARAGE."),
    ("HEAVYWEIGHT", "HEAVYWEIGHT", "WIN IN THE GT."),
    ("FEATHERWEIGHT", "FEATHERWEIGHT", "WIN IN THE SPRINT."),
    ("SIDEWAYS", "SIDEWAYS", "HOLD ONE SLIDE FOR 3 SECONDS."),
    ("CARVE_UP", "CARVE UP", "GAIN 5 PLACES IN ONE RACE."),
    ("TOW", "TOW", "10 SECONDS OF SLIPSTREAM IN ONE RACE."),
    ("HEAD_TO_HEAD", "HEAD TO HEAD", "FINISH A TWO-PLAYER RACE."),
    ("WET_WEATHER", "WET WEATHER", "WIN A RACE IN THE RAIN."),
    ("TOURIST", "TOURIST", "RACE ON EVERY CIRCUIT."),
    ("LAUNCHED", "LIGHTS OUT", "NAIL A PERFECT START."),
    ("ROAD_TRIP", "ROAD TRIP", "10 KM IN ONE FREE-ROAM RUN."),
    ("LONG_HAUL", "LONG HAUL", "DRIVE 100 KM IN FREE ROAM."),
]
BY_ID = {a[0]: a for a in ACHIEVEMENTS}


def unlock(profile, ach_id):
    """Returns the achievement's title if this unlocked it now, else None."""
    got = profile.setdefault("ach", {})
    if ach_id in got or ach_id not in BY_ID:
        return None
    got[ach_id] = datetime.date.today().isoformat()
    return BY_ID[ach_id][1]


def count(profile):
    return len(profile.get("ach", {})), len(ACHIEVEMENTS)
