"""
Personal Bests Engine
======================
Recalculates all PBs from scratch by querying the workouts table.
Called after every CSV import and every C2 API sync.

PB categories (matching C2 standard):
  Fixed distance : 100m, 500m, 1000m, 2000m, 5000m, 10000m
  Time-based     : 30min, 60min
"""

from models import db, Workout, PersonalBest

# --------------------------------------------------------------------------- #
#  Category definitions                                                         #
# --------------------------------------------------------------------------- #

DISTANCE_CATEGORIES = {
    "100m":    100,
    "500m":    500,
    "1000m":   1000,
    "2000m":   2000,
    "5000m":   5000,
    "10000m":  10000,
}

TIME_CATEGORIES = {
    "30min": 30 * 60,   # seconds
    "60min": 60 * 60,
}


# --------------------------------------------------------------------------- #
#  Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _best_for_exact_distance(target_meters: int) -> Workout | None:
    """
    Find the fastest single piece with distance_meters exactly equal to target.
    Interval pieces are skipped (4x500m is not a 2k), and ties on whole
    seconds are settled by the tenths C2 recorded.
    """
    candidates = [
        w for w in Workout.query.filter(
            Workout.workout_type == "rower",
            Workout.distance_meters == target_meters,
            Workout.time_seconds.isnot(None),
        ).all()
        if not w.is_interval
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda w: (w.time_tenths, w.workout_date, w.id))


def _best_for_time_piece(target_seconds: int) -> Workout | None:
    """
    Find the single piece with time_seconds exactly equal to target and highest
    distance. Interval pieces are skipped (3x10min is not a 30min piece).
    """
    candidates = [
        w for w in Workout.query.filter(
            Workout.workout_type == "rower",
            Workout.time_seconds == target_seconds,
            Workout.distance_meters.isnot(None),
        ).all()
        if not w.is_interval
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda w: (w.distance_meters, -w.workout_date.toordinal(), -w.id))


def _upsert_pb(category: str, value_seconds: int, value_meters, workout: Workout, value_tenths=None) -> None:
    """
    Insert or update the PersonalBest row for a given category.
    Stores previous_value for delta display.
    """
    existing = PersonalBest.query.filter_by(category=category).first()

    if existing is None:
        pb = PersonalBest(
            category       = category,
            value_seconds  = value_seconds,
            value_meters   = value_meters,
            value_tenths   = value_tenths,
            workout_id     = workout.id,
            achieved_date  = workout.workout_date,
            previous_value = None,
        )
        db.session.add(pb)
    else:
        if existing.workout_id == workout.id:
            # Same piece as before: just refresh the figures (fills in tenths
            # for PBs stored before they were tracked).
            existing.value_seconds = value_seconds
            existing.value_tenths  = value_tenths
            existing.value_meters  = value_meters
            return
        # Only update if this is genuinely better
        is_better = False
        if value_meters is not None:
            # Time piece: higher metres = better
            is_better = (existing.value_meters is None or value_meters > existing.value_meters)
        else:
            # Distance piece: lower seconds = better
            old = existing.value_tenths or (existing.value_seconds or 0) * 10
            new = value_tenths or value_seconds * 10
            is_better = (existing.value_seconds is None or new < old)

        if is_better:
            existing.previous_value = existing.value_seconds
            existing.value_seconds  = value_seconds
            existing.value_tenths   = value_tenths
            existing.value_meters   = value_meters
            existing.workout_id     = workout.id
            existing.achieved_date  = workout.workout_date


# --------------------------------------------------------------------------- #
#  Public API                                                                   #
# --------------------------------------------------------------------------- #

def recalculate_all_pbs() -> None:
    """
    Recalculate all personal bests from the workouts table.
    Existing PB rows are updated in place via _upsert_pb, which preserves
    previous_value for delta display when a genuinely better result is
    found. Categories with no matching workout at all are removed.
    Safe to call repeatedly — idempotent.
    """
    matched_categories = set()

    # A stored PB held by an interval piece (counted wrongly by older
    # versions) would never be replaced, because replacement needs a *better*
    # result. Drop those so the real best is picked up.
    for pb in PersonalBest.query.all():
        held = db.session.get(Workout, pb.workout_id) if pb.workout_id else None
        if held is not None and held.is_interval:
            db.session.delete(pb)
    db.session.flush()

    # Fixed-distance PBs
    for category, meters in DISTANCE_CATEGORIES.items():
        best = _best_for_exact_distance(meters)
        if best is not None:
            matched_categories.add(category)
            _upsert_pb(
                category      = category,
                value_seconds = best.time_seconds,
                value_meters  = None,
                value_tenths  = best.time_tenths,
                workout       = best,
            )

    # Time-piece PBs
    for category, seconds in TIME_CATEGORIES.items():
        best = _best_for_time_piece(seconds)
        if best is not None:
            matched_categories.add(category)
            _upsert_pb(
                category      = category,
                value_seconds = seconds,
                value_meters  = best.distance_meters,
                workout       = best,
            )

    # Drop PBs for categories that no longer have any matching workout
    stale_categories = (set(DISTANCE_CATEGORIES) | set(TIME_CATEGORIES)) - matched_categories
    if stale_categories:
        PersonalBest.query.filter(PersonalBest.category.in_(stale_categories)).delete(synchronize_session=False)

    db.session.commit()


def _season_year(d) -> int:
    """Concept2 seasons run 1 May to 30 April; the year the season starts."""
    return d.year if d.month >= 5 else d.year - 1


def progression_for_category(category: str, view: str = "records") -> list[dict]:
    """
    Progression for one PB category.

    view="records" (default): only the workouts that set a new personal best at
    the time they happened, in date order: the classic record staircase.
    view="seasons": the best single piece in each season (1 May to 30 April),
    whether or not it was an all-time record, so a quiet year still shows.
    Uses the same category-matching filters as recalculate_all_pbs() above,
    just scanning the whole history instead of taking only the best.
    """
    if category in DISTANCE_CATEGORIES:
        target = DISTANCE_CATEGORIES[category]
        workouts = (
            Workout.query
            .filter(Workout.workout_type == "rower", Workout.distance_meters == target,
                    Workout.time_seconds.isnot(None))
            .order_by(Workout.workout_date.asc(), Workout.id.asc())
            .all()
        )
        pieces = [w for w in workouts if not w.is_interval]
        score = lambda w: w.time_tenths           # lower is better

        def point(w):
            m, t = divmod(w.time_tenths, 600)
            return {
                "date": w.workout_date.isoformat(), "workout_id": w.id,
                "value_seconds": w.time_seconds,
                "value_formatted": f"{m}:{t // 10:02d}.{t % 10}" if w.raw_json else w.time_formatted,
            }
        better = lambda new, old: new < old
    elif category in TIME_CATEGORIES:
        target = TIME_CATEGORIES[category]
        workouts = (
            Workout.query
            .filter(Workout.workout_type == "rower", Workout.time_seconds == target,
                    Workout.distance_meters.isnot(None))
            .order_by(Workout.workout_date.asc(), Workout.id.asc())
            .all()
        )
        pieces = [w for w in workouts if not w.is_interval]
        score = lambda w: w.distance_meters       # higher is better

        def point(w):
            return {"date": w.workout_date.isoformat(), "workout_id": w.id,
                    "value_meters": w.distance_meters}
        better = lambda new, old: new > old
    else:
        return []

    if view == "seasons":
        best_by_season = {}
        for w in pieces:
            sy = _season_year(w.workout_date)
            cur = best_by_season.get(sy)
            if cur is None or better(score(w), score(cur)):
                best_by_season[sy] = w
        out = []
        for sy in sorted(best_by_season):
            p = point(best_by_season[sy])
            p["season"] = f"{sy}/{str(sy + 1)[2:]}"
            out.append(p)
        return out

    best, points = None, []
    for w in pieces:
        if best is None or better(score(w), best):
            best = score(w)
            p = point(w)
            p["season"] = f"{_season_year(w.workout_date)}/{str(_season_year(w.workout_date) + 1)[2:]}"
            points.append(p)
    return points


def attempted_categories(start, end) -> set:
    """
    PB categories genuinely attempted between two dates: a single piece rowed at
    exactly that distance or for exactly that time, whether or not it was a new
    PB. (Used by the PB-season challenge, which used to count only PBs *set*.)
    """
    ws = Workout.query.filter(
        Workout.workout_type == "rower",
        Workout.workout_date >= start, Workout.workout_date <= end,
    ).all()
    found = set()
    for w in ws:
        if w.is_interval:
            continue
        for cat, m in DISTANCE_CATEGORIES.items():
            if w.distance_meters == m:
                found.add(cat)
        for cat, secs in TIME_CATEGORIES.items():
            if w.time_seconds == secs:
                found.add(cat)
    return found


PB_SCORECARD_ORDER = ["100m", "500m", "1000m", "2000m", "5000m", "10000m", "30min", "60min"]


def _tenths_from_text(text):
    """'6:43.3' -> 4033; '1:40' -> 600 (no tenths); None if unreadable."""
    try:
        mins, rest = str(text).split(":")
        secs, _, tenth = rest.partition(".")
        return (int(mins) * 60 + int(secs)) * 10 + (int(tenth[:1]) if tenth else 0)
    except (ValueError, AttributeError):
        return None


def _gap_text(diff_tenths):
    s = diff_tenths / 10
    if s >= 60:
        m, r = divmod(round(s * 10), 600)
        return f"+{m}:{r // 10:02d}.{r % 10}"
    return f"+{s:.1f}s"


def pb_scorecard(max_seasons: int | None = None) -> dict:
    """
    One row per PB category, one column per season (1 May to 30 April): the best
    single piece in that season and how far it was from the all-time PB, plus how
    long the PB has stood. Built from progression_for_category(view="seasons").
    """
    from datetime import date
    rows, all_seasons = [], set()
    per_cat = {}
    for cat in PB_SCORECARD_ORDER:
        if cat not in DISTANCE_CATEGORIES and cat not in TIME_CATEGORIES:
            continue
        pts = progression_for_category(cat, "seasons")
        if pts:
            per_cat[cat] = pts
            all_seasons.update(p["season"] for p in pts)
    seasons = sorted(all_seasons)
    if max_seasons:
        seasons = seasons[-max_seasons:]

    for cat, pts in per_cat.items():
        is_time = cat in TIME_CATEGORIES
        if is_time:
            key = lambda p: p["value_meters"]
            best = max(pts, key=key)
        else:
            def key(p):
                return _tenths_from_text(p.get("value_formatted")) or p["value_seconds"] * 10
            best = min(pts, key=key)
        by_season = {p["season"]: p for p in pts}
        cells = []
        for s in seasons:
            p = by_season.get(s)
            if not p:
                cells.append(None)
                continue
            if is_time:
                diff = best["value_meters"] - p["value_meters"]
                value, gap = f"{p['value_meters']:,}m", ("" if diff == 0 else f"-{diff:,}m")
            else:
                diff = key(p) - key(best)
                value, gap = p.get("value_formatted") or "", ("" if diff == 0 else _gap_text(diff))
            cells.append({"value": value, "gap": gap, "is_pb": diff == 0, "workout_id": p["workout_id"]})
        try:
            stood = (date.today() - date.fromisoformat(best["date"])).days
        except (ValueError, KeyError):
            stood = None
        rows.append({"category": cat, "cells": cells, "pb_season": best["season"], "stood_days": stood,
                     "stood_text": (f"{stood / 365:.1f} years" if stood and stood >= 365 else f"{stood} days") if stood is not None else ""})
    return {"seasons": seasons, "rows": rows}
