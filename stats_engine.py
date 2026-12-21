"""
Extra stats — everything on the Stats page and the Heart rate / Power charts.

Pure computation over the Workout table (plus the raw Concept2 result stored
in Workout.raw_json). Nothing here writes to the database.

Settings (read from the Flask config, set from .env in app.py):
  MAX_HR     your maximum heart rate. Heart-rate zones are 60/70/80/90 % of
             it. Unset = the highest heart rate ever recorded, or, for the
             classic colour bands, the fixed 109/124/140/157 bpm cut-offs.
  WEIGHT_KG  your weight, only used to show watts per kilo.
"""

import math
from collections import defaultdict
from datetime import date, timedelta
from statistics import median, pstdev

from flask import current_app
from sqlalchemy import func

from models import db, Workout, PersonalBest

# --------------------------------------------------------------------------- #
#  Result cache                                                                 #
# --------------------------------------------------------------------------- #
# The Stats pages scan the whole history, so results are kept in memory until
# the data changes. The cache key is a cheap fingerprint of the workouts table
# plus the settings and the date, so a sync, import, delete, stroke-data
# download or new day all produce a fresh calculation. Off under TESTING
# (STATS_CACHE config) so tests never see each other's results.

_CACHE: dict = {}
_VERSION = 0


def invalidate_cache():
    """Forget every cached result (call after changing data the fingerprint can't see)."""
    global _VERSION
    _VERSION += 1
    _CACHE.clear()


def _fingerprint():
    from models import lifetime_offset
    n, mx_id, sum_id, dist, secs, synced = db.session.query(
        func.count(Workout.id), func.max(Workout.id), func.sum(Workout.id),
        func.sum(Workout.distance_meters), func.sum(Workout.time_seconds), func.max(Workout.synced_at),
    ).one()
    return (n, mx_id, sum_id, dist, secs, str(synced), lifetime_offset(), _cfg("MAX_HR"), _cfg("WEIGHT_KG"),
            date.today().toordinal(), _VERSION)


def cached(fn):
    """Memoise fn(*args) until the data changes."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not _cfg("STATS_CACHE", False):
            return fn(*args, **kwargs)
        key = (fn.__name__, args, tuple(sorted(kwargs.items())))
        fp = _fingerprint()
        hit = _CACHE.get(key)
        if hit and hit[0] == fp:
            return hit[1]
        value = fn(*args, **kwargs)
        _CACHE[key] = (fp, value)
        return value
    return wrapper


# --------------------------------------------------------------------------- #
#  Small helpers                                                                #
# --------------------------------------------------------------------------- #

FIXED_HR_BOUNDS = (109, 124, 140, 157)   # the app's original zone cut-offs
ZONE_NAMES = ["Zone 1 · Recovery", "Zone 2 · Aerobic", "Zone 3 · Tempo",
              "Zone 4 · Threshold", "Zone 5 · Max"]


def fmt_time_tenths(tenths) -> str:
    """Tenths of a second -> m:ss.t (or h:mm:ss.t)."""
    if tenths is None:
        return "—"
    tenths = int(round(tenths))
    h, rem = divmod(tenths, 36000)
    m, rem = divmod(rem, 600)
    s, t = divmod(rem, 10)
    return f"{h}:{m:02d}:{s:02d}.{t}" if h else f"{m}:{s:02d}.{t}"


def fmt_pace(seconds) -> str:
    if seconds is None:
        return "—"
    tenths = int(round(seconds * 10))
    m, rem = divmod(tenths, 600)
    return f"{m}:{rem // 10:02d}.{rem % 10}"


def watts_from_pace(pace_seconds_per_500) -> float | None:
    """Concept2's formula: watts = 2.80 / (seconds per metre)^3."""
    if not pace_seconds_per_500 or pace_seconds_per_500 <= 0:
        return None
    return 2.80 / (pace_seconds_per_500 / 500.0) ** 3


def _raw(w: Workout) -> dict:
    return w.raw_json if isinstance(w.raw_json, dict) else {}


def _single_pieces():
    """Rower workouts that are one continuous piece with a time and a distance."""
    ws = Workout.query.filter(
        Workout.workout_type == "rower",
        Workout.time_seconds.isnot(None), Workout.time_seconds > 0,
        Workout.distance_meters.isnot(None), Workout.distance_meters > 0,
    ).order_by(Workout.workout_date.asc(), Workout.id.asc()).all()
    return [w for w in ws if not w.is_interval]


def _cfg(name, default=None):
    try:
        v = current_app.config.get(name, default)
    except RuntimeError:
        return default
    if not v and name in ("MAX_HR", "WEIGHT_KG"):       # entered on the Setup page instead of .env
        try:
            from models import get_setting
            raw = get_setting(name.lower())
            return (int(float(raw)) if name == "MAX_HR" else float(raw)) if raw else default
        except Exception:
            return default
    return v


# --------------------------------------------------------------------------- #
#  Heart rate settings                                                          #
# --------------------------------------------------------------------------- #

def recorded_max_hr() -> int | None:
    return db.session.query(func.max(Workout.heart_rate_max)).filter(Workout.workout_type == "rower").scalar()


def effective_max_hr() -> int | None:
    """MAX_HR from .env, else the highest heart rate on record."""
    return _cfg("MAX_HR") or recorded_max_hr()


def hr_bounds() -> tuple:
    """Four upper cut-offs (bpm) for zones 1-4. Zone 5 is everything above."""
    configured = _cfg("MAX_HR")
    if configured:
        return tuple(round(configured * p) for p in (0.60, 0.70, 0.80, 0.90))
    return FIXED_HR_BOUNDS


def hr_zone_index(bpm) -> int | None:
    """0-4 for zones 1-5, None if there is no reading."""
    if not bpm:
        return None
    b = hr_bounds()
    for i, upper in enumerate(b):
        if bpm < upper:
            return i
    return 4


# --------------------------------------------------------------------------- #
#  2k predictor                                                                 #
# --------------------------------------------------------------------------- #

def predict_2k_pace(distance_m, time_tenths) -> float:
    """
    Predicted 2000m average pace (seconds per 500m) from one piece, using the
    rule of thumb (Paul's law) that pace changes by about 5 s/500m for every
    doubling of distance: the 2k is faster than a 5k, slower than a 1k.
    """
    pace = (time_tenths / 10.0) / distance_m * 500.0
    return pace - 5.0 * math.log2(distance_m / 2000.0)


@cached
def two_k_prediction(today=None) -> dict:
    """
    Predict a 2k from your best recent hard pieces (1,000-10,000 m or
    10-60 minutes, within the last 180 days). Every distance bucket
    contributes its best piece; the headline is the middle of those
    predictions. An estimate, assuming each piece was a max effort.
    """
    today = today or date.today()
    since = today - timedelta(days=180)
    pieces = [w for w in _single_pieces()
              if w.workout_date >= since and 1000 <= w.distance_meters <= 20000
              and 600 <= w.time_seconds <= 3600 and w.distance_meters != 2000]
    # Best piece per rounded-distance bucket (same distance = same test).
    best_by_bucket = {}
    for w in pieces:
        key = round(w.distance_meters / 500) * 500
        pace = predict_2k_pace(w.distance_meters, w.time_tenths)
        if key not in best_by_bucket or pace < best_by_bucket[key][0]:
            best_by_bucket[key] = (pace, w)

    sources = []
    for key, (pace, w) in sorted(best_by_bucket.items()):
        sources.append({
            "distance": w.distance_meters, "date": w.workout_date,
            "workout_id": w.id,
            "piece_time": fmt_time_tenths(w.time_tenths),
            "predicted_time_s": pace * 4, "predicted": fmt_time_tenths(pace * 40),
            "predicted_pace": fmt_pace(pace),
        })

    pb = PersonalBest.query.filter_by(category="2000m").first()
    out = {"sources": sources, "headline": None, "pb": pb, "retest": None,
           "range": None}
    if not sources:
        return out

    preds = sorted(s["predicted_time_s"] for s in sources)
    mid = median(preds)
    out["headline"] = fmt_time_tenths(mid * 10)
    out["headline_seconds"] = mid
    out["range"] = (fmt_time_tenths(preds[0] * 10), fmt_time_tenths(preds[-1] * 10))

    if pb and pb.value_seconds:
        pb_s = (pb.value_tenths or pb.value_seconds * 10) / 10
        gap = pb_s - mid
        age = pb.days_since_achieved
        if gap >= 2:
            out["retest"] = (f"Your recent rowing predicts about {fmt_time_tenths(mid * 10)}, "
                             f"{gap:.1f}s faster than your 2k PB. Worth a retest.")
        elif age is not None and age > 90 and gap > -2:
            out["retest"] = (f"Your 2k PB is {age} days old and your recent form matches it. "
                             "A good time to test.")
        else:
            out["retest"] = "Your recent rowing doesn't point to a faster 2k than your PB yet."
    return out


# --------------------------------------------------------------------------- #
#  Best efforts at any distance / duration                                      #
# --------------------------------------------------------------------------- #

EFFORT_DISTANCES = [500, 1000, 1500, 2000, 3000, 4000, 5000, 6000, 8000, 10000, 15000, 21097]
EFFORT_TIMES_MIN = [5, 10, 20, 30, 60]


def _points_for(w: Workout):
    """
    [(time_tenths, metres)] checkpoints through a piece, starting at (0, 0).
    Per-stroke data when it has been fetched, otherwise the split boundaries.
    Returns (points, source) or (None, None).
    """
    sd = w.stroke_data
    if isinstance(sd, list) and len(sd) > 20:
        try:
            pts = [(0, 0.0)]
            last_d = sd[-1]["d"]
            # Stroke distance is in tenths of a metre in C2's API; detect
            # rather than assume, by comparing with the piece's own distance.
            scale = 10.0 if last_d > (w.distance_meters or 0) * 3 else 1.0
            for s in sd:
                pts.append((float(s["t"]), s["d"] / scale))
            if pts[-1][1] > 0:
                return pts, "strokes"
        except (KeyError, TypeError):
            pass
    splits = (_raw(w).get("workout") or {}).get("splits") or []
    pts, t, d = [(0, 0.0)], 0.0, 0.0
    for s in splits:
        st, sd_ = s.get("time"), s.get("distance")
        if not isinstance(st, (int, float)) or not isinstance(sd_, (int, float)) or st <= 0 or sd_ <= 0:
            return None, None
        t += st
        d += sd_
        pts.append((t, d))
    if len(pts) >= 2 and _splits_match_piece(w, t, d):
        return pts, "splits"
    return None, None


def _splits_match_piece(w: Workout, total_tenths: float, total_metres: float) -> bool:
    """Splits are only trusted when they add up to the workout itself (within 5%).
    A JustRow session of 57 m in 1:36 whose single split claimed 22,119 m in 1:35.5
    once made every 'best effort' a 2-second-per-500m impossibility."""
    dist, secs = w.distance_meters or 0, w.time_seconds or 0
    if dist and abs(total_metres - dist) > max(25, dist * 0.05):
        return False
    if secs and abs(total_tenths / 10 - secs) > max(5, secs * 0.05):
        return False
    return True


def _time_at_distance(pts, dist):
    """Interpolated elapsed tenths at a cumulative distance."""
    lo, hi = 0, len(pts) - 1
    if dist > pts[-1][1]:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if pts[mid][1] < dist:
            lo = mid + 1
        else:
            hi = mid
    if lo == 0:
        return pts[0][0]
    (t0, d0), (t1, d1) = pts[lo - 1], pts[lo]
    return t0 if d1 == d0 else t0 + (t1 - t0) * (dist - d0) / (d1 - d0)


def _dist_at_time(pts, t):
    if t > pts[-1][0]:
        return None
    lo, hi = 0, len(pts) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if pts[mid][0] < t:
            lo = mid + 1
        else:
            hi = mid
    if lo == 0:
        return pts[0][1]
    (t0, d0), (t1, d1) = pts[lo - 1], pts[lo]
    return d0 if t1 == t0 else d0 + (d1 - d0) * (t - t0) / (t1 - t0)


def _best_window_time(pts, source, dist):
    """
    Fastest elapsed tenths to cover `dist` anywhere inside the piece. With
    stroke data every stroke is a candidate start. With only splits, windows
    start or end on a split boundary and the time inside a split is
    interpolated (even pace within a split), which is exact whenever the
    distance is a multiple of the split length.
    """
    total = pts[-1][1]
    if total < dist - 0.5:
        return None
    best = None

    def consider(dt):
        nonlocal best
        if dt is not None and dt > 0 and (best is None or dt < best):
            best = dt

    for t0, d0 in pts:                                   # windows starting at a checkpoint
        if d0 + dist > total + 0.5:
            break
        t1 = _time_at_distance(pts, min(d0 + dist, total))
        consider(None if t1 is None else t1 - t0)
    if source == "splits":
        for t1, d1 in pts:                               # windows ending at a checkpoint
            if d1 - dist < -0.5:
                continue
            t0 = _time_at_distance(pts, max(d1 - dist, 0))
            consider(None if t0 is None else t1 - t0)
    return best


def _best_window_distance(pts, source, tenths):
    """Furthest metres covered in `tenths` of a second anywhere inside the piece (see _best_window_time)."""
    total_t = pts[-1][0]
    if total_t < tenths - 1:
        return None
    best = None

    def consider(dd):
        nonlocal best
        if dd is not None and dd > 0 and (best is None or dd > best):
            best = dd

    for t0, d0 in pts:
        if t0 + tenths > total_t + 1:
            break
        d1 = _dist_at_time(pts, min(t0 + tenths, total_t))
        consider(None if d1 is None else d1 - d0)
    if source == "splits":
        for t1, d1 in pts:
            if t1 - tenths < -1:
                continue
            d0 = _dist_at_time(pts, max(t1 - tenths, 0))
            consider(None if d0 is None else d1 - d0)
    return best


def _collect_efforts(since=None, until=None):
    """
    Raw best efforts: ({distance: {tenths, workout, source}}, {minutes: {metres,
    workout, source}}, pieces, pieces_with_detail), optionally limited to
    workouts dated from `since` to `until` inclusive.
    """
    dist_best = {d: None for d in EFFORT_DISTANCES}
    time_best = {m: None for m in EFFORT_TIMES_MIN}
    with_detail = 0
    pieces = [w for w in _single_pieces()
              if (since is None or w.workout_date >= since) and (until is None or w.workout_date <= until)]

    for w in pieces:
        pts, source = _points_for(w)
        if not pts:
            # CSV rows and pieces without splits still count as a whole piece.
            for d in EFFORT_DISTANCES:
                if w.distance_meters == d:
                    t = w.time_tenths
                    cur = dist_best[d]
                    if cur is None or t < cur["tenths"]:
                        dist_best[d] = {"tenths": t, "workout": w, "source": "whole piece"}
            for m in EFFORT_TIMES_MIN:
                if w.time_seconds == m * 60:
                    cur = time_best[m]
                    if cur is None or w.distance_meters > cur["metres"]:
                        time_best[m] = {"metres": w.distance_meters, "workout": w, "source": "whole piece"}
            continue
        with_detail += 1
        for d in EFFORT_DISTANCES:
            t = _best_window_time(pts, source, d)
            if t is not None and (dist_best[d] is None or t < dist_best[d]["tenths"]):
                dist_best[d] = {"tenths": t, "workout": w,
                                "source": "whole piece" if abs(pts[-1][1] - d) < 1 else source}
        for m in EFFORT_TIMES_MIN:
            dd = _best_window_distance(pts, source, m * 600)
            if dd is not None and (time_best[m] is None or dd > time_best[m]["metres"]):
                time_best[m] = {"metres": round(dd), "workout": w,
                                "source": "whole piece" if abs(pts[-1][0] - m * 600) < 2 else source}

    return dist_best, time_best, len(pieces), with_detail


@cached
def best_efforts() -> dict:
    """
    Fastest time for each standard distance, and furthest distance for each
    duration, inside any single piece. Uses per-stroke data where it has been
    fetched and split boundaries otherwise, so a 6k rowed in 500m splits still
    yields its best 500, 1000, 1500 ... windows. Interval pieces are skipped.
    """
    dist_best, time_best, n_pieces, with_detail = _collect_efforts()

    dist_rows = []
    for d in EFFORT_DISTANCES:
        e = dist_best[d]
        if e:
            pace = e["tenths"] / 10 / d * 500
            dist_rows.append({"label": f"{d:,}m", "time": fmt_time_tenths(e["tenths"]),
                              "pace": fmt_pace(pace), "date": e["workout"].workout_date,
                              "workout_id": e["workout"].id, "source": e["source"]})
    time_rows = []
    for m in EFFORT_TIMES_MIN:
        e = time_best[m]
        if e:
            pace = (m * 60) / e["metres"] * 500
            time_rows.append({"label": f"{m} min", "metres": f"{e['metres']:,}m",
                              "pace": fmt_pace(pace), "date": e["workout"].workout_date,
                              "workout_id": e["workout"].id, "source": e["source"]})
    return {"distances": dist_rows, "times": time_rows,
            "pieces": n_pieces, "with_detail": with_detail}


def uncached_stroke_workouts(limit=None):
    """Single pieces C2 has per-stroke data for that we haven't fetched yet."""
    out = []
    for w in reversed(_single_pieces()):
        if _raw(w).get("stroke_data") is True and not isinstance(w.stroke_data, list):
            out.append(w)
            if limit and len(out) >= limit:
                break
    return out


# --------------------------------------------------------------------------- #
#  Heart rate                                                                   #
# --------------------------------------------------------------------------- #

def _avg_hr(w: Workout):
    hr = _raw(w).get("heart_rate")
    if isinstance(hr, dict):
        v = hr.get("average")
        if isinstance(v, (int, float)) and v > 0:
            return v
    return None


@cached
def hr_efficiency_series(days=None) -> list[dict]:
    """
    Metres per heartbeat for steady pieces of 10+ minutes with a heart-rate
    reading. The higher it is, the more speed you get for each beat, which is
    the cleanest sign of an improving aerobic engine. Only comparable between
    pieces at similar effort, so the rolling line is the trend to watch.
    """
    out = []
    cutoff = date.today() - timedelta(days=days) if days else None
    for w in _single_pieces():
        if w.time_seconds < 600 or (cutoff and w.workout_date < cutoff):
            continue
        hr = _avg_hr(w)
        if not hr:
            continue
        beats = hr * (w.time_seconds / 60.0)
        pace = (w.time_seconds / w.distance_meters) * 500
        out.append({
            "date": w.workout_date.isoformat(), "workout_id": w.id,
            "avg_hr": round(hr), "pace_seconds": round(pace, 1),
            "pace_str": fmt_pace(pace),
            "metres_per_beat": round(w.distance_meters / beats, 3),
            "distance_km": round(w.distance_meters / 1000, 1),
        })
    # Rolling mean of the last 8 pieces
    for i, pt in enumerate(out):
        win = [p["metres_per_beat"] for p in out[max(0, i - 7): i + 1]]
        pt["rolling"] = round(sum(win) / len(win), 3)
    return out


def _zone_seconds_for(w: Workout):
    """
    Seconds spent in each zone for one workout, and whether it is exact.
    Exact when per-stroke heart rate has been fetched; otherwise the whole
    work time is put in the zone of the average heart rate (approximate).
    """
    sd = w.stroke_data
    zones = [0.0] * 5
    if isinstance(sd, list) and len(sd) > 20:
        prev_t, ok = 0.0, False
        for s in sd:
            t = s.get("t")
            if not isinstance(t, (int, float)):
                continue
            dt = max(0.0, (t - prev_t) / 10.0)
            prev_t = t
            z = hr_zone_index(s.get("hr"))
            if z is not None:
                zones[z] += dt
                ok = True
        if ok:
            return zones, True
    hr = _avg_hr(w)
    z = hr_zone_index(hr)
    if z is None or not w.time_seconds:
        return None, False
    zones[z] = float(w.time_seconds)
    return zones, False


@cached
def hr_zone_weeks(weeks=26) -> dict:
    """Minutes per heart-rate zone for each of the last `weeks` weeks (Monday start)."""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    start = monday - timedelta(weeks=weeks - 1)
    rows = Workout.query.filter(
        Workout.workout_type == "rower", Workout.workout_date >= start
    ).all()
    by_week = defaultdict(lambda: [0.0] * 5)
    exact = approx = no_hr = 0
    for w in rows:
        z, is_exact = _zone_seconds_for(w)
        if z is None:
            no_hr += 1
            continue
        exact += is_exact
        approx += (not is_exact)
        wk = w.workout_date - timedelta(days=w.workout_date.weekday())
        for i in range(5):
            by_week[wk][i] += z[i]
    labels, series = [], [[] for _ in range(5)]
    d = start
    while d <= monday:
        labels.append(d.isoformat())
        z = by_week.get(d, [0.0] * 5)
        for i in range(5):
            series[i].append(round(z[i] / 60.0, 1))
        d += timedelta(weeks=1)
    b = hr_bounds()
    bands = [f"under {b[0]}", f"{b[0]}-{b[1] - 1}", f"{b[1]}-{b[2] - 1}", f"{b[2]}-{b[3] - 1}", f"{b[3]}+"]
    return {"labels": labels, "zones": [{"name": ZONE_NAMES[i], "band": bands[i], "minutes": series[i]}
                                        for i in range(5)],
            "exact": exact, "approx": approx, "no_hr": no_hr,
            "max_hr": effective_max_hr(), "max_hr_from_env": bool(_cfg("MAX_HR"))}


# --------------------------------------------------------------------------- #
#  Split analysis: pace fade and consistency                                    #
# --------------------------------------------------------------------------- #

def split_analysis(workout: Workout) -> dict | None:
    """
    Pace fade (second half minus first half, seconds per 500m: positive means
    you slowed down) and consistency (spread of the split paces) for a piece
    with at least 3 valid splits. None for intervals and CSV imports.
    """
    if workout.is_interval:
        return None
    from blueprints.tracker import _compute_splits
    paces = [s["pace_seconds"] for s in _compute_splits(workout) if s["pace_seconds"] is not None]
    if len(paces) < 3:
        return None
    half = len(paces) // 2
    first = sum(paces[:half]) / half
    second = sum(paces[len(paces) - half:]) / half
    fade = second - first
    spread = pstdev(paces)
    if abs(fade) < 0.5:
        shape = "Even pace"
    elif fade < 0:
        shape = "Negative split (got faster)"
    else:
        shape = "Positive split (faded)"
    return {"fade": round(fade, 1), "spread": round(spread, 1), "shape": shape,
            "fastest": fmt_pace(min(paces)), "slowest": fmt_pace(max(paces)),
            "count": len(paces)}


@cached
def fade_summary(limit=40) -> dict:
    """Average fade and spread over recent split-timed pieces of 2k and over."""
    rows = []
    for w in reversed(_single_pieces()):
        if w.distance_meters < 2000:
            continue
        a = split_analysis(w)
        if a:
            rows.append((w, a))
        if len(rows) >= limit:
            break
    if not rows:
        return {"count": 0}
    fades = [a["fade"] for _, a in rows]
    return {
        "count": len(rows),
        "avg_fade": round(sum(fades) / len(fades), 1),
        "negative": sum(1 for f in fades if f < -0.5),
        "even": sum(1 for f in fades if abs(f) <= 0.5),
        "positive": sum(1 for f in fades if f > 0.5),
        "avg_spread": round(sum(a["spread"] for _, a in rows) / len(rows), 1),
        "recent": [{"workout": w, "distance": w.distance_meters, "time": w.time_formatted, **a}
                   for w, a in rows[:8]],
    }


# --------------------------------------------------------------------------- #
#  Power and drag factor                                                        #
# --------------------------------------------------------------------------- #

@cached
def power_series(days=None) -> list[dict]:
    """Average watts (from pace, the way the Concept2 monitor shows it) and drag factor per piece."""
    cutoff = date.today() - timedelta(days=days) if days else None
    out = []
    weight = _cfg("WEIGHT_KG")
    for w in _single_pieces():
        if cutoff and w.workout_date < cutoff:
            continue
        pace = (w.time_seconds / w.distance_meters) * 500
        watts = watts_from_pace(pace)
        drag = _raw(w).get("drag_factor")
        out.append({
            "date": w.workout_date.isoformat(), "workout_id": w.id,
            "watts": round(watts, 1) if watts else None,
            "watts_per_kg": round(watts / weight, 2) if watts and weight else None,
            "drag_factor": drag if isinstance(drag, (int, float)) and drag > 0 else None,
            "duration_min": round(w.time_seconds / 60, 1),
        })
    for i, pt in enumerate(out):
        win = [p["watts"] for p in out[max(0, i - 9): i + 1] if p["watts"]]
        pt["rolling_watts"] = round(sum(win) / len(win), 1) if win else None
    return out


@cached
def power_summary() -> dict:
    series = power_series()
    if not series:
        return {}
    weight = _cfg("WEIGHT_KG")
    # "Best" power only means something for longer pieces (a 100m is all sprint).
    solid = [s for s in series if s["duration_min"] >= 5 and s["watts"]]
    best = max(solid, key=lambda s: s["watts"]) if solid else None
    last30 = [s["watts"] for s in series
              if s["watts"] and s["date"] >= (date.today() - timedelta(days=30)).isoformat()]
    drags = [s["drag_factor"] for s in series[-15:] if s["drag_factor"]]
    return {
        "weight": weight,
        "best": best,
        "best_per_kg": round(best["watts"] / weight, 2) if best and weight else None,
        "avg30": round(sum(last30) / len(last30), 1) if last30 else None,
        "avg30_per_kg": round(sum(last30) / len(last30) / weight, 2) if last30 and weight else None,
        "drag_recent": round(sum(drags) / len(drags)) if drags else None,
        "drag_range": (min(drags), max(drags)) if drags else None,
    }


# --------------------------------------------------------------------------- #
#  Year / month totals and calendar                                             #
# --------------------------------------------------------------------------- #

def _bucket_stats(workouts):
    metres = sum(w.total_distance_meters for w in workouts)
    work_s = sum(w.time_seconds or 0 for w in workouts)
    work_m = sum(w.distance_meters or 0 for w in workouts)
    total_s = sum(w.total_time_seconds for w in workouts)
    pace = (work_s / work_m) * 500 if work_s and work_m else None
    return {
        "workouts": len(workouts), "metres": metres,
        "hours": round(total_s / 3600, 1),
        "pace": fmt_pace(pace) if pace else "—",
        "calories": sum(w.total_calories or 0 for w in workouts),
        "days": len({w.workout_date for w in workouts}),
    }


@cached
def period_totals(months=24) -> dict:
    """Totals per calendar year and per month for the last `months` months."""
    ws = Workout.query.filter_by(workout_type="rower").order_by(Workout.workout_date.asc()).all()
    by_year, by_month = defaultdict(list), defaultdict(list)
    for w in ws:
        by_year[w.workout_date.year].append(w)
        by_month[(w.workout_date.year, w.workout_date.month)].append(w)

    years = []
    prev_m = None
    for y in sorted(by_year):
        s = _bucket_stats(by_year[y])
        s["year"] = y
        s["change"] = round((s["metres"] - prev_m) / prev_m * 100) if prev_m else None
        prev_m = s["metres"]
        years.append(s)

    today = date.today()
    keys, y, m = [], today.year, today.month
    for _ in range(months):
        keys.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    keys.reverse()
    rows = []
    for (y, m) in keys:
        s = _bucket_stats(by_month.get((y, m), []))
        s["label"] = date(y, m, 1).strftime("%b %Y")
        s["key"] = f"{y}-{m:02d}"
        rows.append(s)
    mx = max((r["metres"] for r in rows), default=0)
    for r in rows:
        r["bar"] = round(r["metres"] / mx * 100) if mx else 0
    return {"years": list(reversed(years)), "months": list(reversed(rows))}


def calendar_month(year: int, month: int) -> dict:
    """Weeks (Mon-Sun) of one month with the rowing done on each day."""
    first = date(year, month, 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    ws = Workout.query.filter(
        Workout.workout_type == "rower",
        Workout.workout_date >= first, Workout.workout_date < nxt,
    ).all()
    by_day = defaultdict(list)
    for w in ws:
        by_day[w.workout_date].append(w)
    start = first - timedelta(days=first.weekday())
    weeks, d = [], start
    while d < nxt:
        week = []
        for _ in range(7):
            items = by_day.get(d, [])
            week.append({
                "date": d, "in_month": d.month == month,
                "count": len(items),
                "metres": sum(w.total_distance_meters for w in items),
                "pb": False,
            })
            d += timedelta(days=1)
        weeks.append(week)
    pb_dates = {pb.achieved_date for pb in PersonalBest.query.filter(
        PersonalBest.achieved_date >= first, PersonalBest.achieved_date < nxt).all()}
    for week in weeks:
        for cell in week:
            cell["pb"] = cell["date"] in pb_dates
    total = _bucket_stats(ws)
    prev = first - timedelta(days=1)
    return {"weeks": weeks, "total": total, "title": first.strftime("%B %Y"),
            "prev": f"{prev.year}-{prev.month:02d}",
            "next": f"{nxt.year}-{nxt.month:02d}" if nxt <= date.today().replace(day=1) + timedelta(days=32) else None}


# --------------------------------------------------------------------------- #
#  Realistic targets                                                            #
# --------------------------------------------------------------------------- #

TARGET_SEASONS = 3   # how many Concept2 seasons (including the current one) targets look back over


def season_bounds(today=None):
    """
    Concept2 seasons run 1 May to 30 April. Returns (current_start,
    previous_start). The window for targets starts TARGET_SEASONS - 1 seasons
    before the current one (see window_start).
    """
    today = today or date.today()
    year = today.year if today.month >= 5 else today.year - 1
    return date(year, 5, 1), date(year - 1, 5, 1)


def window_start(today=None, seasons=TARGET_SEASONS) -> date:
    cur, _ = season_bounds(today)
    return date(cur.year - (seasons - 1), 5, 1)


def _season_label(start: date) -> str:
    return f"{start.year}/{str(start.year + 1)[2:]}"


def _pace_after(pace_other, d_other, d_target):
    """Paul's-law pace at d_target predicted from a pace rowed at d_other."""
    return pace_other + 5.0 * math.log2(d_target / d_other)


def _predict_time_for_distance(pairs, target_m, own):
    """Median predicted seconds for target_m from (metres, seconds) pairs 0.25x-4x away."""
    preds = []
    for d, t in pairs:
        if d == own or not (target_m / 4 <= d <= target_m * 4):
            continue
        pace = _pace_after(t / d * 500, d, target_m)
        preds.append(pace * target_m / 500)
    return median(preds) if len(preds) >= 2 else None


def _predict_distance_for_time(pairs, target_s, own):
    """Median predicted metres in target_s from (metres, seconds) pairs 0.25x-4x away in duration."""
    preds = []
    for d, t in pairs:
        if t == own or not (target_s / 4 <= t <= target_s * 4):
            continue
        pace0 = t / d * 500
        lo, hi = 100.0, 60000.0
        for _ in range(60):                     # solve d_t * pace(d_t) / 500 = target_s
            mid = (lo + hi) / 2
            if mid * _pace_after(pace0, d, mid) / 500 > target_s:
                hi = mid
            else:
                lo = mid
        preds.append((lo + hi) / 2)
    return median(preds) if len(preds) >= 2 else None


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


@cached
def realistic_targets(today=None) -> dict:
    """
    Targets for every standard distance and duration you rowed in the last
    three Concept2 seasons (1 May to 30 April).

    For each one: your best in that window; what your *other* efforts predict
    for it (5 s/500m per doubling of distance); a realistic target that is
    half the gap to that prediction, but never less than 0.5 % or more than 2 %
    better than your best; and a stretch target at the full gap, 1 % to 3 %.
    Season-on-season change is shown so you can see how fast you have really
    been improving.
    """
    today = today or date.today()
    cur_start, prev_start = season_bounds(today)
    first_start = window_start(today)
    d_all, t_all, n_pieces, _ = _collect_efforts(since=first_start)
    d_prev, t_prev, _, _ = _collect_efforts(since=prev_start, until=cur_start - timedelta(days=1))
    d_cur, t_cur, _, _ = _collect_efforts(since=cur_start)

    pairs = []                                   # (metres, seconds) for every effort in the window
    for d, e in d_all.items():
        if e:
            pairs.append((d, e["tenths"] / 10))
    for m, e in t_all.items():
        if e:
            pairs.append((e["metres"], m * 60))

    rows = []

    def pace_str(sec, metres):
        return fmt_pace(sec / metres * 500)

    for d in EFFORT_DISTANCES:
        e = d_all[d]
        if not e:
            continue
        best = e["tenths"] / 10
        pred = _predict_time_for_distance(pairs, d, d)
        gap = max(0.0, best - pred) if pred else 0.0
        real = best - _clamp(gap * 0.5, best * 0.005, best * 0.02)
        stretch = best - _clamp(gap, best * 0.01, best * 0.03)
        change = None
        if d_prev[d] and d_cur[d]:
            change = d_cur[d]["tenths"] / 10 - d_prev[d]["tenths"] / 10
        rows.append({
            "label": f"{d:,}m", "kind": "distance", "workout_id": e["workout"].id, "date": e["workout"].workout_date,
            "best": fmt_time_tenths(best * 10), "best_pace": pace_str(best, d),
            "predicted": fmt_time_tenths(pred * 10) if pred else None,
            "target": fmt_time_tenths(real * 10), "target_pace": pace_str(real, d), "target_gain": best - real,
            "stretch": fmt_time_tenths(stretch * 10), "stretch_pace": pace_str(stretch, d),
            "season_change": change, "source": e["source"],
        })

    for m in EFFORT_TIMES_MIN:
        e = t_all[m]
        if not e:
            continue
        secs = m * 60
        best = e["metres"]
        pred = _predict_distance_for_time(pairs, secs, secs)
        gap = max(0.0, pred - best) if pred else 0.0
        real = best + _clamp(gap * 0.5, best * 0.005, best * 0.02)
        stretch = best + _clamp(gap, best * 0.01, best * 0.03)
        change = None
        if t_prev[m] and t_cur[m]:
            change = t_cur[m]["metres"] - t_prev[m]["metres"]
        rows.append({
            "label": f"{m} min", "kind": "time", "workout_id": e["workout"].id, "date": e["workout"].workout_date,
            "best": f"{best:,}m", "best_pace": pace_str(secs, best),
            "predicted": f"{round(pred):,}m" if pred else None,
            "target": f"{round(real):,}m", "target_pace": pace_str(secs, real), "target_gain": real - best,
            "stretch": f"{round(stretch):,}m", "stretch_pace": pace_str(secs, stretch),
            "season_change": change, "source": e["source"],
        })

    return {
        "rows": rows, "pieces": n_pieces,
        "window": ", ".join(_season_label(date(y, 5, 1)) for y in range(first_start.year, cur_start.year + 1)),
        "since": first_start,
    }


# --------------------------------------------------------------------------- #
#  Heart rate analysis                                                          #
# --------------------------------------------------------------------------- #

SEASON_MONTHS = [5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3, 4]    # a Concept2 season starts in May
MONTH_NAMES = {1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
               7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"}
PACE_BANDS = [("slower than 2:20", 140, 9999), ("2:10 to 2:20", 130, 140), ("2:00 to 2:10", 120, 130),
              ("1:50 to 2:00", 110, 120), ("faster than 1:50", 0, 110)]


def season_start_year(d: date) -> int:
    return d.year if d.month >= 5 else d.year - 1


def season_name(start_year: int) -> str:
    return f"{start_year}/{str(start_year + 1)[2:]}"


def _hr_info(w: Workout) -> dict | None:
    """{avg, max, min, end} for a workout, or None when no heart rate was recorded."""
    hr = _raw(w).get("heart_rate")
    out = {"avg": None, "max": None, "min": None, "end": None}
    if isinstance(hr, dict):
        for key, src in (("avg", "average"), ("max", "max"), ("min", "min"), ("end", "ending")):
            v = hr.get(src)
            if isinstance(v, (int, float)) and v > 0:
                out[key] = v
    if out["max"] is None and w.heart_rate_max:
        out["max"] = w.heart_rate_max
    return out if (out["avg"] or out["max"]) else None


def _split_hr_decoupling(w: Workout):
    """
    Aerobic decoupling for one piece: how much less speed you get per heartbeat in
    the second half than the first. Needs 4+ splits that carry heart rate.
    Returns {"decoupling", "hr_drift", "first_hr", "second_hr"} or None.
    """
    from blueprints.tracker import _compute_splits
    pts = [(s["pace_seconds"], s["hr_avg"]) for s in _compute_splits(w)
           if s["pace_seconds"] and isinstance(s.get("hr_avg"), (int, float)) and s["hr_avg"] > 0]
    if len(pts) < 4:
        return None
    half = len(pts) // 2
    a, b = pts[:half], pts[len(pts) - half:]
    speed = lambda grp: sum(500.0 / p for p, _ in grp) / len(grp)
    hr = lambda grp: sum(h for _, h in grp) / len(grp)
    e1, e2 = speed(a) / hr(a), speed(b) / hr(b)
    return {"decoupling": round((e1 - e2) / e1 * 100, 1),
            "hr_drift": round((hr(b) - hr(a)) / hr(a) * 100, 1),
            "first_hr": round(hr(a)), "second_hr": round(hr(b))}


@cached
def hr_analysis() -> dict | None:
    """Everything on the Stats page's heart rate section. None when there is no heart rate data."""
    rows = []
    for w in Workout.query.filter_by(workout_type="rower").order_by(Workout.workout_date.asc()).all():
        info = _hr_info(w)
        if info:
            rows.append((w, info))
    total = Workout.query.filter_by(workout_type="rower").count()
    if not rows:
        return None

    # --- headline numbers
    with_max = [(w, i) for w, i in rows if i["max"]]
    top_w, top_i = max(with_max, key=lambda x: x[1]["max"]) if with_max else (None, None)
    avgs = [i["avg"] for _, i in rows if i["avg"]]
    last_year = [i["avg"] for w, i in rows if i["avg"] and w.workout_date >= date.today() - timedelta(days=365)]

    # --- per season per month
    seasons = sorted({season_start_year(w.workout_date) for w, _ in rows}, reverse=True)[:5]
    cell = defaultdict(lambda: {"max": None, "max_wid": None, "avgs": [], "n": 0})
    for w, i in rows:
        sy = season_start_year(w.workout_date)
        if sy not in seasons:
            continue
        c = cell[(sy, w.workout_date.month)]
        c["n"] += 1
        if i["max"] and (c["max"] is None or i["max"] > c["max"]):
            c["max"], c["max_wid"] = i["max"], w.id
        if i["avg"]:
            c["avgs"].append(i["avg"])
    season_max = {sy: max((c["max"] for (y, _), c in cell.items() if y == sy and c["max"]), default=None) for sy in seasons}
    month_rows = []
    for m in SEASON_MONTHS:
        cells = []
        for sy in seasons:
            c = cell.get((sy, m))
            cells.append({
                "max": c["max"] if c else None, "wid": c["max_wid"] if c else None,
                "avg": round(sum(c["avgs"]) / len(c["avgs"])) if c and c["avgs"] else None,
                "n": c["n"] if c else 0,
                "is_season_max": bool(c and c["max"] and c["max"] == season_max[sy]),
            })
        month_rows.append({"month": MONTH_NAMES[m], "cells": cells})
    season_summary = []
    for sy in seasons:
        sw = [(w, i) for w, i in rows if season_start_year(w.workout_date) == sy]
        a = [i["avg"] for _, i in sw if i["avg"]]
        season_summary.append({"name": season_name(sy), "max": season_max[sy],
                               "avg": round(sum(a) / len(a)) if a else None, "workouts": len(sw)})

    # --- average heart rate at a given pace (steady pieces of 10+ minutes)
    band_rows = []
    for label, lo, hi in PACE_BANDS:
        cells = []
        for sy in seasons:
            vals = [i["avg"] for w, i in rows if i["avg"] and season_start_year(w.workout_date) == sy
                    and w.time_seconds and w.time_seconds >= 600 and w.distance_meters and not w.is_interval
                    and lo <= (w.time_seconds / w.distance_meters) * 500 < hi]
            cells.append({"avg": round(sum(vals) / len(vals)) if vals else None, "n": len(vals)})
        if any(c["n"] for c in cells):
            band_rows.append({"band": label, "cells": cells})

    # --- by session length
    length_rows = []
    for label, lo, hi in (("under 20 min", 0, 1200), ("20 to 40 min", 1200, 2400), ("over 40 min", 2400, 10**9)):
        sel = [(w, i) for w, i in rows if w.time_seconds and lo <= w.time_seconds < hi]
        a = [i["avg"] for _, i in sel if i["avg"]]
        m = [i["max"] for _, i in sel if i["max"]]
        if sel:
            length_rows.append({"label": label, "n": len(sel), "avg": round(sum(a) / len(a)) if a else None,
                                "max": max(m) if m else None})

    # --- heart rate on test pieces
    tests = []
    for dist in (2000, 5000, 6000, 10000):
        pieces = [(w, i) for w, i in rows if w.distance_meters == dist and not w.is_interval and w.time_seconds]
        if pieces:
            tests.append({"label": f"{dist:,}m", "pieces": [
                {"workout": w, "date": w.workout_date, "time": fmt_time_tenths(w.time_tenths),
                 "avg": round(i["avg"]) if i["avg"] else None, "max": i["max"]}
                for w, i in reversed(pieces[-5:])]})

    # --- aerobic decoupling on long pieces
    drift = []
    for w, _ in reversed(rows):
        if w.time_seconds and w.time_seconds >= 1800 and not w.is_interval:
            d = _split_hr_decoupling(w)
            if d:
                drift.append({"workout": w, **d})
        if len(drift) >= 10:
            break
    drift_summary = None
    if drift:
        dec = [d["decoupling"] for d in drift]
        drift_summary = {"count": len(drift), "avg": round(sum(dec) / len(dec), 1),
                         "good": sum(1 for x in dec if x < 5), "rows": drift[:6]}

    # --- time in zones per season
    zone_rows = []
    for sy in seasons:
        z = [0.0] * 5
        exact = 0
        for w, _ in rows:
            if season_start_year(w.workout_date) != sy:
                continue
            zs, ex = _zone_seconds_for(w)
            if zs:
                exact += ex
                for k in range(5):
                    z[k] += zs[k]
        tot = sum(z)
        zone_rows.append({"name": season_name(sy), "hours": round(tot / 3600, 1),
                          "pct": [round(x / tot * 100) if tot else 0 for x in z], "exact": exact})

    return {
        "with_hr": len(rows), "total": total, "pct": round(len(rows) / total * 100) if total else 0,
        "top": {"max": top_i["max"], "workout": top_w} if top_w else None,
        "avg_all": round(sum(avgs) / len(avgs)) if avgs else None,
        "avg_year": round(sum(last_year) / len(last_year)) if last_year else None,
        "seasons": [season_name(s) for s in seasons], "months": month_rows, "season_summary": season_summary,
        "bands": band_rows, "lengths": length_rows, "tests": tests, "drift": drift_summary,
        "zones": zone_rows, "zone_names": ZONE_NAMES, "bounds": hr_bounds(),
        "max_hr": effective_max_hr(), "max_hr_from_env": bool(_cfg("MAX_HR")),
    }


# --------------------------------------------------------------------------- #
#  Season review and next-four-weeks volume                                     #
# --------------------------------------------------------------------------- #

REVIEW_PIECES = (2000, 5000, 6000, 10000)


def available_seasons() -> list:
    """Start years of every season that has rowing in it, newest first."""
    ds = [d for (d,) in db.session.query(Workout.workout_date).filter(Workout.workout_type == "rower").distinct()]
    return sorted({season_start_year(d) for d in ds}, reverse=True)


def _longest_streak(days) -> int:
    best = run = 0
    prev = None
    for d in sorted(set(days)):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        best = max(best, run)
        prev = d
    return best


def _season_workouts(sy: int):
    return (Workout.query.filter(Workout.workout_type == "rower",
                                 Workout.workout_date >= date(sy, 5, 1),
                                 Workout.workout_date < date(sy + 1, 5, 1))
            .order_by(Workout.workout_date.asc()).all())


@cached
def season_review(start_year: int) -> dict:
    """A one-season summary with the previous season alongside. Plain data only."""
    cur, prev = _season_workouts(start_year), _season_workouts(start_year - 1)
    if not cur:
        return {"name": season_name(start_year), "empty": True}
    c, p = _bucket_stats(cur), (_bucket_stats(prev) if prev else None)

    def monthly(ws):
        by = defaultdict(int)
        for w in ws:
            by[w.workout_date.month] += w.total_distance_meters
        return by
    mc, mp = monthly(cur), monthly(prev)
    months = [{"month": MONTH_NAMES[m], "metres": mc.get(m, 0), "prev": mp.get(m, 0)} for m in SEASON_MONTHS]
    top_month = max(months, key=lambda r: r["metres"])
    longest = max(cur, key=lambda w: w.total_distance_meters)
    weeks = {(w.workout_date.isocalendar()[0], w.workout_date.isocalendar()[1]) for w in cur}

    pieces = []
    for dist in REVIEW_PIECES:
        def best(ws):
            xs = [w for w in ws if w.distance_meters == dist and not w.is_interval and w.time_tenths]
            return min(xs, key=lambda w: w.time_tenths) if xs else None
        b, pb_ = best(cur), best(prev)
        if b:
            pieces.append({"label": f"{dist:,}m", "time": fmt_time_tenths(b.time_tenths), "date": b.workout_date,
                           "workout_id": b.id,
                           "prev": fmt_time_tenths(pb_.time_tenths) if pb_ else None,
                           "diff": round((b.time_tenths - pb_.time_tenths) / 10, 1) if pb_ else None})

    from models import PersonalBest
    pbs_set = (PersonalBest.query.filter(PersonalBest.achieved_date >= date(start_year, 5, 1),
                                         PersonalBest.achieved_date < date(start_year + 1, 5, 1)).count())
    hrs = [h for h in (_hr_info(w) for w in cur) if h and h["max"]]
    return {
        "name": season_name(start_year), "empty": False, "totals": c, "prev": p,
        "prev_name": season_name(start_year - 1),
        "change": round((c["metres"] - p["metres"]) / p["metres"] * 100) if p and p["metres"] else None,
        "months": months, "top_month": top_month,
        "longest": {"metres": longest.total_distance_meters, "date": longest.workout_date, "workout_id": longest.id},
        "active_weeks": len(weeks), "streak": _longest_streak([w.workout_date for w in cur]),
        "pieces": pieces, "pbs_set": pbs_set,
        "max_hr": max(h["max"] for h in hrs) if hrs else None,
        "in_progress": date.today() < date(start_year + 1, 5, 1),
    }


def next_four_weeks() -> dict | None:
    """
    A cautious volume plan: the recent weekly average, then +5%, +10%, +10%, and a
    lighter week (-30%) to finish. Needs six weeks of rowing in the last eight.
    """
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    start = monday - timedelta(weeks=8)
    ws = Workout.query.filter(Workout.workout_type == "rower", Workout.workout_date >= start,
                              Workout.workout_date < monday).all()
    per_week = [0] * 8
    for w in ws:
        per_week[(w.workout_date - start).days // 7] += w.total_distance_meters
    if sum(1 for m in per_week if m > 0) < 6:
        return None
    base = round(sum(per_week[-4:]) / 4 / 1000) * 1000
    if base <= 0:
        return None
    steps = [(1.05, "Build"), (1.10, "Build"), (1.10, "Peak"), (0.70, "Lighter week")]
    sessions = max(1, round(len([w for w in ws if w.workout_date >= start + timedelta(weeks=4)]) / 4))
    weeks = []
    for i, (mult, label) in enumerate(steps):
        m = round(base * mult / 1000) * 1000
        weeks.append({"starts": monday + timedelta(weeks=i + 1), "label": label, "metres": m,
                      "per_session": round(m / sessions / 500) * 500})
    return {"base": base, "sessions": sessions, "weeks": weeks,
            "last_weeks": [{"starts": start + timedelta(weeks=i), "metres": m} for i, m in enumerate(per_week)]}
