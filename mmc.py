"""
Concept2 Million Meter Club: the physical gifts, by rowing milestone (UK / Ireland).

Source: the "Free Prizes from Concept2" table on concept2.co.uk/community/million-meter-club
(pin at 1, 5, 10, 15, 20 and every 5M; T-shirt 1M; long-sleeve 5M; sweatshirt 10M; shorts and
T-shirt 15M; sports bag 20M; "additional prizes" from 25M and every 5M).
Certificates (one per million) are deliberately left out: only physical gifts count here.
Each machine has its own club, so this counts RowErg metres only (never SkiErg/BikeErg).

Edit GIFTS if Concept2 changes the prize list: {metres: "what you get"}.
"""
from sqlalchemy import func

GIFTS = {
    1_000_000:  "Club pin and T-shirt",
    5_000_000:  "Club pin and long-sleeve T-shirt",
    10_000_000: "Club pin and sweatshirt",
    15_000_000: "Club pin, rowing shorts and T-shirt",
    20_000_000: "Club pin and sports bag",
}
for _m in range(25_000_000, 100_000_001, 5_000_000):     # a pin every 5M, plus Concept2's "additional prizes"
    GIFTS[_m] = "Club pin and additional prizes"


def rower_club_meters() -> int:
    """RowErg metres for the club: rower workouts plus the catch-up offset (rowing counted
    on the Concept2 logbook that the API does not return)."""
    from models import db, Workout, lifetime_offset
    rowed = db.session.query(func.sum(Workout.total_distance_meters)).filter(
        Workout.workout_type == "rower").scalar() or 0
    return int(rowed) + lifetime_offset()


def next_gift(meters: int):
    """Progress toward the next physical gift, or None past the last milestone."""
    upcoming = [m for m in sorted(GIFTS) if m > meters]
    if not upcoming:
        return None
    target = upcoming[0]
    earned = [m for m in sorted(GIFTS) if m <= meters]
    prev = earned[-1] if earned else 0
    return {
        "meters": meters, "target": target, "gift": GIFTS[target],
        "label": f"{target // 1_000_000}M",
        "pct": round(meters / target * 100, 1),
        "since_last_pct": round((meters - prev) / (target - prev) * 100, 1),
        "to_go": target - meters,
        "last": ({"target": prev, "gift": GIFTS[prev], "label": f"{prev // 1_000_000}M"} if prev else None),
    }
