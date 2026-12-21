"""
Build 1B + 1C — Ergbook Blueprint
Dashboard, PB board, pace trend, efficiency scatter, CAWR load chart.

HR zone filters: register in app.py after blueprint import:
    from blueprints.tracker import hr_zone_class, hr_zone_name
    app.jinja_env.filters['hr_zone_class'] = hr_zone_class
    app.jinja_env.filters['hr_zone_name']  = hr_zone_name
"""

import csv
import glob
import io
import os
import sqlite3
from datetime import date, datetime, timedelta
from collections import defaultdict
from urllib.parse import urlencode

from flask import Blueprint, Response, abort, current_app, jsonify, redirect, render_template, request, send_from_directory, url_for
from sqlalchemy import func

from models import db, Workout, PersonalBest

tracker_bp = Blueprint("tracker", __name__)


# ── HR zone helpers (registered as Jinja2 filters in app.py) ──────────────

def _hr_zone(bpm):
    """Zone number 1-5 for a reading, using MAX_HR from .env when set (60/70/80/90 %)."""
    from stats_engine import hr_zone_index
    z = hr_zone_index(bpm)
    return None if z is None else z + 1


def hr_zone_class(bpm):
    """Return a CSS class string for a heart rate value."""
    z = _hr_zone(bpm) if bpm is not None else None
    return f"hr-zone-{z}" if z else ""


def hr_zone_name(bpm):
    """Return a human-readable zone label for a heart rate value."""
    from stats_engine import ZONE_NAMES
    z = _hr_zone(bpm) if bpm is not None else None
    return ZONE_NAMES[z - 1] if z else ""


# ── Helpers ────────────────────────────────────────────────────────────────

def _rower():
    return Workout.query.filter_by(workout_type="rower")


def _compute_streak():
    rows = (
        db.session.query(Workout.workout_date)
        .filter_by(workout_type="rower")
        .distinct()
        .order_by(Workout.workout_date.desc())
        .all()
    )
    if not rows:
        return 0
    dates = sorted({r.workout_date for r in rows}, reverse=True)
    today = date.today()
    if dates[0] < today - timedelta(days=1):
        return 0
    streak = 1
    for i in range(1, len(dates)):
        if dates[i - 1] - dates[i] == timedelta(days=1):
            streak += 1
        else:
            break
    return streak


def _latest_run():
    """(first_day, last_day) of the most recent run of consecutive rowing days, or None."""
    dates = sorted({r[0] for r in db.session.query(Workout.workout_date).filter_by(workout_type="rower").all()},
                   reverse=True)
    if not dates:
        return None
    end = start = dates[0]
    for d in dates[1:]:
        if start - d == timedelta(days=1):
            start = d
        else:
            break
    return start, end


def _workouts_this_week():
    monday = date.today() - timedelta(days=date.today().weekday())
    return _rower().filter(Workout.workout_date >= monday).count()


def _workouts_this_month():
    today = date.today()
    return _rower().filter(Workout.workout_date >= today.replace(day=1)).count()


def _lifetime_meters():
    from models import lifetime_total
    return lifetime_total()


def _abbreviate_meters(m):
    """Dashboard hero figure: full precision only below 1,000m."""
    if m >= 1_000_000:
        return f"{m / 1_000_000:.1f}M"
    if m >= 1_000:
        return f"{m / 1_000:.1f}k"
    return str(m)


def _nearest_milestone(meters):
    for m, label in [
        (100_000, "100k"), (250_000, "250k"), (500_000, "500k"),
        (1_000_000, "1M"), (2_000_000, "2M"), (5_000_000, "5M"),
        (10_000_000, "10M"), (25_000_000, "25M"), (50_000_000, "50M"),
        (100_000_000, "100M"),
    ]:
        if meters < m:
            return m, label
    return None, None


def _heatmap_data(weeks=52):
    today = date.today()
    start = today - timedelta(weeks=weeks)
    rows = (
        db.session.query(Workout.workout_date, func.sum(Workout.total_distance_meters))
        .filter_by(workout_type="rower")
        .filter(Workout.workout_date >= start)
        .group_by(Workout.workout_date)
        .all()
    )
    by_date = {r[0]: r[1] for r in rows}
    values = [v for v in by_date.values() if v]
    if values:
        mx = max(values)
        thresholds = [mx * 0.25, mx * 0.5, mx * 0.75, mx]
    else:
        thresholds = [5000, 10000, 15000, 20000]

    def level(m):
        if not m:
            return 0
        for i, t in enumerate(thresholds, 1):
            if m <= t:
                return i
        return 4

    days, d = [], start
    while d <= today:
        m = by_date.get(d, 0)
        days.append({"date": d.isoformat(), "meters": m or 0, "level": level(m), "dow": d.weekday()})
        d += timedelta(days=1)
    return days


def _pace_series(days=365):
    q = _rower().filter(Workout.avg_pace_seconds.isnot(None))
    if days:
        q = q.filter(Workout.workout_date >= date.today() - timedelta(days=days))
    workouts = q.order_by(Workout.workout_date.asc()).all()
    result = []
    for w in workouts:
        m, s = divmod(w.avg_pace_seconds, 60)
        result.append({
            "date":            w.workout_date.isoformat(),
            "pace_seconds":    w.avg_pace_seconds,
            "pace_str":        f"{m}:{s:02d}",
            "distance_meters": w.distance_meters,
            "distance_km":     round((w.distance_meters or 0) / 1000, 1),
        })
    return result


def _rolling_avg_pace(series, window=10):
    out = []
    for i, pt in enumerate(series):
        start = max(0, i - window + 1)
        window_paces = [series[j]["pace_seconds"] for j in range(start, i + 1)]
        avg = sum(window_paces) / len(window_paces)
        out.append({**pt, "rolling_avg_seconds": round(avg, 1)})
    return out


def _efficiency_series(days=365):
    q = (
        _rower()
        .filter(Workout.avg_pace_seconds.isnot(None))
        .filter(Workout.avg_stroke_rate.isnot(None))
    )
    if days:
        q = q.filter(Workout.workout_date >= date.today() - timedelta(days=days))
    workouts = q.order_by(Workout.workout_date.asc()).all()
    result = []
    for w in workouts:
        m, s = divmod(w.avg_pace_seconds, 60)
        result.append({
            "date":         w.workout_date.isoformat(),
            "pace_seconds": w.avg_pace_seconds,
            "pace_str":     f"{m}:{s:02d}",
            "stroke_rate":  w.avg_stroke_rate,
            "distance_km":  round((w.distance_meters or 0) / 1000, 1),
        })
    return result


def _cawr_series():
    rows = (
        db.session.query(Workout.workout_date, func.sum(Workout.distance_meters))
        .filter_by(workout_type="rower")
        .group_by(Workout.workout_date)
        .order_by(Workout.workout_date.asc())
        .all()
    )
    if not rows:
        return []

    by_date  = {r[0]: r[1] for r in rows}
    first_day = min(by_date.keys())
    last_day  = date.today()

    all_days, d = [], first_day
    while d <= last_day:
        all_days.append((d, by_date.get(d, 0)))
        d += timedelta(days=1)

    CHRONIC = 42
    ACUTE   = 7
    cutoff  = last_day - timedelta(days=730)
    result  = []

    for i, (day, _) in enumerate(all_days):
        if i < CHRONIC - 1:
            continue
        acute_window   = [m for _, m in all_days[max(0, i - ACUTE + 1):i + 1]]
        chronic_window = [m for _, m in all_days[i - CHRONIC + 1:i + 1]]
        acute_avg      = sum(acute_window)   / len(acute_window)
        chronic_avg    = sum(chronic_window) / len(chronic_window)
        cawr = round(acute_avg / chronic_avg, 3) if chronic_avg else None
        if day < cutoff:
            continue
        result.append({
            "date":        day.isoformat(),
            "acute_avg":   round(acute_avg),
            "chronic_avg": round(chronic_avg),
            "cawr":        cawr,
        })

    return result


# ── Routes ─────────────────────────────────────────────────────────────────

def _next_sync():
    """Next automatic sync as text, or None when the scheduler is switched off."""
    if current_app.testing or not current_app.config.get("RUN_SCHEDULER", True):
        return None
    from scheduler import next_sync_label
    return next_sync_label()


@tracker_bp.route("/")
def dashboard():
    import sync_status

    lifetime_m = _lifetime_meters()
    next_milestone, next_label = _nearest_milestone(lifetime_m)
    milestone_pct = round((lifetime_m / next_milestone) * 100, 1) if next_milestone else None
    last = _rower().order_by(Workout.workout_date.desc()).first()
    from mmc import rower_club_meters, next_gift
    mmc = next_gift(rower_club_meters())
    summary = {
        "mmc":                 mmc,
        "lifetime_meters":     lifetime_m,
        "lifetime_meters_short": _abbreviate_meters(lifetime_m),
        "lifetime_km":         round(lifetime_m / 1000, 1),
        "workouts_week":       _workouts_this_week(),
        "workouts_month":      _workouts_this_month(),
        "streak":              _compute_streak(),
        "next_milestone":      next_milestone,
        "next_label":          next_label,
        "milestone_pct":       milestone_pct,
        "meters_to_milestone": (next_milestone - lifetime_m) if next_milestone else None,
        "last_workout":        last,
    }
    today = date.today()
    run = _latest_run()
    summary["streak_link"] = (url_for("tracker.workout_list", date_from=run[0].isoformat(), date_to=run[1].isoformat())
                              if run else None)
    summary["week_link"] = url_for("tracker.workout_list", date_from=(today - timedelta(days=today.weekday())).isoformat())
    summary["month_link"] = url_for("tracker.workout_list", date_from=today.replace(day=1).isoformat())
    return render_template(
        "tracker/dashboard.html",
        summary=summary,
        heatmap=_heatmap_data(52),
        sync_status=sync_status.get_status(),
        next_sync=_next_sync(),
        setup_needed=_needs_setup(),
    )


def _needs_setup():
    from blueprints.setup import needs_setup
    return needs_setup()


@tracker_bp.route("/workouts")
def workout_list():
    page = request.args.get("page", 1, type=int)
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    min_distance = request.args.get("min_distance", type=int)
    max_distance = request.args.get("max_distance", type=int)

    query = _rower()
    if date_from:
        try:
            query = query.filter(Workout.workout_date >= date.fromisoformat(date_from))
        except ValueError:
            date_from = ""   # bad input from a hand-edited URL — ignore rather than 400
    if date_to:
        try:
            query = query.filter(Workout.workout_date <= date.fromisoformat(date_to))
        except ValueError:
            date_to = ""
    if min_distance is not None:
        query = query.filter(Workout.distance_meters >= min_distance)
    if max_distance is not None:
        query = query.filter(Workout.distance_meters <= max_distance)

    workouts = query.order_by(Workout.workout_date.desc()).paginate(page=page, per_page=50, error_out=False)

    # Precomputed so prev/next links and the filter form carry filters across
    # pages without needing Jinja's `do` extension (not enabled in app.py).
    filter_qs = urlencode({k: v for k, v in {
        "date_from": date_from, "date_to": date_to,
        "min_distance": min_distance, "max_distance": max_distance,
    }.items() if v not in (None, "")})

    return render_template(
        "tracker/workouts.html", workouts=workouts, filter_qs=filter_qs,
        date_from=date_from, date_to=date_to,
        min_distance=min_distance, max_distance=max_distance,
    )


@tracker_bp.route("/workouts/<int:workout_id>/notes", methods=["POST"])
def workout_save_notes(workout_id):
    if not current_app.config.get("ALLOW_WORKOUT_EDITS"):
        abort(403)
    workout = db.get_or_404(Workout, workout_id)
    notes = request.form.get("notes", "").strip()[:2000]
    workout.notes = notes or None
    db.session.commit()
    return redirect(url_for("tracker.workout_detail", workout_id=workout_id))


@tracker_bp.route("/workouts/<int:workout_id>/delete", methods=["POST"])
def workout_delete(workout_id):
    """
    Delete a workout (e.g. a bad or duplicated sync). Leaves a tombstone so
    sync/CSV import don't bring it back, detaches anything that pointed at
    it, then recomputes PBs and badges from what's left.
    """
    if not current_app.config.get("ALLOW_WORKOUT_EDITS"):
        abort(403)
    from models import Badge, DeletedWorkout, PersonalBest, WodHistory
    from pb_engine import recalculate_all_pbs
    from badge_engine import evaluate_badges

    workout = db.get_or_404(Workout, workout_id)

    if not db.session.get(DeletedWorkout, workout_id):
        db.session.add(DeletedWorkout(id=workout_id))

    # Badges earned on this workout go back to locked; evaluate_badges below
    # re-awards any that the remaining data still justifies.
    for badge in Badge.query.filter_by(workout_id=workout_id).all():
        badge.earned_date = None
        badge.workout_id = None
    for wod in WodHistory.query.filter_by(actual_workout_id=workout_id).all():
        wod.actual_workout_id = None
        wod.completed = False
    # recalculate_all_pbs only replaces a PB with a *better* result, so a PB
    # held by this workout must be dropped for it to be rebuilt from the rest.
    PersonalBest.query.filter_by(workout_id=workout_id).delete()

    db.session.delete(workout)
    db.session.commit()

    try:
        recalculate_all_pbs()
        evaluate_badges()
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Post-delete PB/badge recalc failed: {e}")

    return redirect(url_for("tracker.workout_list", deleted=1))


MIN_PLAUSIBLE_PACE = 55  # seconds per 500m; faster than any real rower
BEST_SPLIT_MIN_METERS = 500  # shorter bits are warm-up strokes or cut-short pieces, not real splits


def _compute_splits(workout: Workout) -> list[dict]:
    """
    Per-split breakdown from raw_json, shared by the workout detail page and
    the head-to-head comparison page. raw_json is NULL for CSV-imported
    workouts, so this returns [] for those — same limitation the detail
    page already has today.
    """
    raw = workout.raw_json or {}
    raw_splits = (raw.get("workout") or {}).get("splits") or []
    splits = []
    for i, s in enumerate(raw_splits, 1):
        t    = s.get("time")          # tenths of a second (same as top-level)
        dist = s.get("distance")
        pace_seconds = None
        pace_str = "—"
        # Concept2 sometimes sends zero/negative or junk values (e.g. a split
        # cut short at the end of a piece). A real split has positive time and
        # distance, and no human rows 500m faster than ~0:55, so anything else
        # gets no pace and can never reach the Best Splits table.
        if not isinstance(t, (int, float)) or t <= 0:
            t = None
        if not isinstance(dist, (int, float)) or dist <= 0:
            dist = None
        if t and dist and (t / 10 / dist) * 500 >= MIN_PLAUSIBLE_PACE:
            t_sec = t / 10
            pace_seconds = (t_sec / dist) * 500
            pt = int(round(pace_seconds * 10))
            pm, rem = divmod(pt, 600)
            pace_str = f"{pm}:{rem // 10:02d}.{rem % 10}"
        time_str = "—"
        if t:
            t_sec = int(t / 10)
            tm, ts = divmod(t_sec, 60)
            time_str = f"{tm}:{ts:02d}.{(t % 10)}"

        shr = s.get("heart_rate") or {}
        splits.append({
            "num":             i,
            "distance":        dist,
            "time_str":        time_str,
            "pace_str":        pace_str,
            "pace_seconds":    pace_seconds,
            "stroke_rate":     s.get("stroke_rate"),
            "calories":        s.get("calories_total"),
            "wattminutes":     s.get("wattminutes_total"),
            "hr_min":          shr.get("min"),
            "hr_avg":          shr.get("average"),
            "hr_max":          shr.get("max"),
            "hr_ending":       shr.get("ending"),
        })
    return splits


def _best_splits(limit: int = 10) -> tuple[list[dict], int]:
    """
    All-time fastest single splits by normalized /500m pace, across every
    workout that actually has per-split data. CSV-imported workouts have no
    raw_json and no splits — rather than silently omitting them, this
    returns how many are excluded so the leaderboard can disclose it.

    Filters on `raw_json` truthiness in Python, not a SQL IS NULL check —
    SQLAlchemy's JSON column type stores a Python None as the JSON literal
    "null" on SQLite, not a SQL NULL, so `.is_(None)` silently matches
    nothing at the database level.
    """
    all_workouts = Workout.query.filter_by(workout_type="rower").all()
    excluded = sum(1 for w in all_workouts if not w.raw_json)

    entries = []
    for w in all_workouts:
        if not w.raw_json:
            continue
        for s in _compute_splits(w):
            if s["pace_seconds"] is None or (s["distance"] or 0) < BEST_SPLIT_MIN_METERS:
                continue
            entries.append({**s, "workout_id": w.id, "workout_date": w.workout_date})

    entries.sort(key=lambda e: e["pace_seconds"])
    return entries[:limit], excluded


@tracker_bp.route("/workouts/<int:workout_id>")
def workout_detail(workout_id):
    workout = db.get_or_404(Workout, workout_id)

    # ── Extract enriched fields from raw_json ─────────────────────────────
    raw = workout.raw_json or {}

    # Heart rate (workout-level)
    hr = raw.get("heart_rate") or {}
    heart_rate = {
        "min":     hr.get("min"),
        "average": hr.get("average"),
        "max":     hr.get("max"),
        "ending":  hr.get("ending"),
    } if hr else None

    # Extra performance fields
    extras = {
        "drag_factor":       raw.get("drag_factor"),
        "stroke_count":      raw.get("stroke_count"),
        "wattminutes_total": raw.get("wattminutes_total"),
        "workout_type_name": raw.get("workout_type"),   # e.g. "FixedDistanceSplits"
        "source":            raw.get("source"),         # e.g. "ErgData iOS"
        "weight_class":      raw.get("weight_class"),
        "has_stroke_data":   raw.get("stroke_data") is True,
    }

    # Watts estimate: wattminutes / elapsed minutes
    if extras["wattminutes_total"] and workout.time_seconds:
        elapsed_min = workout.time_seconds / 60
        extras["avg_watts"] = round(extras["wattminutes_total"] / elapsed_min, 1)
    else:
        extras["avg_watts"] = None

    # ── Per-stroke chart data ───────────────────────────────────────────────
    # C2 flags stroke data as available on the result but doesn't include it
    # inline — it's one extra API call per workout, so fetch lazily on first
    # view and cache it in workout.stroke_data rather than during sync.
    # Older rows may still carry the pre-fix boolean flag in this column
    # (see c2_api._map_result_to_workout) — anything that isn't an actual
    # list of strokes is treated as not-yet-fetched and re-fetched below.
    stroke_data = workout.stroke_data
    if not isinstance(stroke_data, list):
        stroke_data = None
    if extras["has_stroke_data"] and not stroke_data:
        from c2_api import C2ApiClient
        client = C2ApiClient.from_app()
        if client.is_configured():
            fetched = client.get_stroke_data(workout.id)
            if fetched:
                workout.stroke_data = fetched
                db.session.commit()
                stroke_data = fetched

    # ── Splits ────────────────────────────────────────────────────────────
    splits = _compute_splits(workout)
    from stats_engine import split_analysis
    split_stats = split_analysis(workout)

    return render_template(
        "tracker/workout_detail.html",
        workout=workout,
        split_stats=split_stats,
        heart_rate=heart_rate,
        extras=extras,
        splits=splits,
        stroke_data=stroke_data,
    )


@tracker_bp.route("/workouts/compare")
def workout_compare():
    """
    Head-to-head split-by-split comparison of two workouts — pick any two
    from the Workouts list. Different granularity from the existing "You vs
    Past You" (monthly aggregates): this is workout-vs-workout.
    """
    a_id = request.args.get("a", type=int)
    b_id = request.args.get("b", type=int)

    error = None
    workout_a = workout_b = None
    splits_a = splits_b = []

    if not a_id or not b_id:
        error = "Pick two workouts from the Workouts list to compare."
    elif a_id == b_id:
        error = "Pick two different workouts to compare."
    else:
        workout_a = Workout.query.filter_by(id=a_id, workout_type="rower").first()
        workout_b = Workout.query.filter_by(id=b_id, workout_type="rower").first()
        if not workout_a or not workout_b:
            error = "One or both workouts couldn't be found."
        else:
            splits_a = _compute_splits(workout_a)
            splits_b = _compute_splits(workout_b)
            if not splits_a or not splits_b:
                error = ("One or both workouts have no split data to compare — this can happen "
                         "for a single continuous piece with no intervals, or a CSV-imported "
                         "workout (no per-split detail is available from a CSV import).")

    return render_template(
        "tracker/workout_compare.html",
        error=error,
        workout_a=workout_a, workout_b=workout_b,
        splits_a=splits_a, splits_b=splits_b,
    )


@tracker_bp.route("/pb")
def personal_bests():
    order   = ["100m", "500m", "1000m", "2000m", "5000m", "10000m", "30min", "60min"]
    pbs_raw = PersonalBest.query.all()
    pb_map  = {pb.category: pb for pb in pbs_raw}
    pbs     = [pb_map[cat] for cat in order if cat in pb_map]
    extras  = [pb for pb in pbs_raw if pb.category not in set(order)]
    pbs.extend(extras)
    best_splits, excluded_count = _best_splits()
    return render_template("tracker/pb.html", pbs=pbs, best_splits=best_splits, excluded_count=excluded_count)


@tracker_bp.route("/insights")
def insights():
    """Deterministic pattern-spotting across the whole history, plus an optional
    AI 'coach's read' that only ever rephrases those same computed facts."""
    from insights_engine import generate_insights_and_gates, group_insights_and_gates, dataset_overview, MIN_TOTAL
    from insights_ai import generate_coach_read

    found, gated = generate_insights_and_gates()
    overview    = dataset_overview()
    groups      = group_insights_and_gates(found, gated)
    coach_read  = generate_coach_read(found, overview)   # None unless USE_AI_INSIGHTS

    return render_template(
        "tracker/insights.html",
        groups=groups,
        overview=overview,
        active_count=len(found),
        coach_read=coach_read,
        min_total=MIN_TOTAL,
    )


@tracker_bp.route("/charts/pace")
def chart_pace():
    days = request.args.get("days", 365, type=int)
    return render_template("tracker/chart_pace.html", days=days)


@tracker_bp.route("/charts/efficiency")
def chart_efficiency():
    days = request.args.get("days", 365, type=int)
    return render_template("tracker/chart_efficiency.html", days=days)


@tracker_bp.route("/charts/load")
def chart_load():
    return render_template("tracker/chart_load.html")


# ── JSON API ───────────────────────────────────────────────────────────────

@tracker_bp.route("/api/data/heatmap")
def api_heatmap():
    return jsonify(_heatmap_data(request.args.get("weeks", 52, type=int)))


@tracker_bp.route("/api/data/summary")
def api_summary():
    lifetime_m = _lifetime_meters()
    last = _rower().order_by(Workout.workout_date.desc()).first()
    return jsonify({
        "lifetime_meters": lifetime_m,
        "total_workouts":  _rower().count(),
        "streak":          _compute_streak(),
        "last_workout": {
            "date":     last.workout_date.isoformat() if last else None,
            "distance": last.distance_meters if last else None,
            "pace":     last.avg_pace_formatted if last else None,
        },
    })


@tracker_bp.route("/api/data/pace")
def api_pace():
    days   = request.args.get("days", 365, type=int)
    series = _pace_series(days=days if days else None)
    series = _rolling_avg_pace(series, window=10)
    return jsonify(series)


@tracker_bp.route("/api/data/efficiency")
def api_efficiency():
    days = request.args.get("days", 365, type=int)
    return jsonify(_efficiency_series(days=days if days else None))


@tracker_bp.route("/api/data/load")
def api_load():
    return jsonify(_cawr_series())


@tracker_bp.route("/api/data/pb_progression/<category>")
def api_pb_progression(category):
    from pb_engine import progression_for_category, DISTANCE_CATEGORIES, TIME_CATEGORIES
    if category not in DISTANCE_CATEGORIES and category not in TIME_CATEGORIES:
        return jsonify([]), 404
    view = "seasons" if request.args.get("view") == "seasons" else "records"
    return jsonify(progression_for_category(category, view))


@tracker_bp.route("/sync", methods=["POST"])
def sync():
    """Manual sync trigger — calls C2 API and runs post-sync jobs."""
    from flask import current_app
    from c2_api import C2ApiClient
    from pb_engine import recalculate_all_pbs
    from badge_engine import evaluate_badges

    app = current_app._get_current_object()

    client = C2ApiClient.from_app()

    if not client.is_configured():
        return jsonify({
            "status":  "error",
            "message": "Not connected to Concept2 yet. Open Setup (/setup) and paste your token.",
        }), 400

    from notify import lifetime_meters, check_and_notify_milestone, notify_badges
    from blueprints.gamification import check_journey_completions
    import sync_status

    # Optional full re-sync from a given date (Settings page): ?since=2016-01-01
    since = None
    raw_since = (request.values.get("since") or "").strip()
    if raw_since:
        try:
            since = date.fromisoformat(raw_since)
        except ValueError:
            return jsonify({"status": "error", "message": "Use a date like 2016-01-01."}), 400

    # Run sync
    before_m = lifetime_meters()
    result = client.sync_workouts(since=since)

    # A re-sync that finds workouts the logbook total already included (the
    # "catch-up" metres) must not push the lifetime total above what Concept2
    # shows: shrink the stored catch-up offset by what was added.
    if since and result.get("inserted", 0) > 0 and not result.get("errors"):
        from models import set_lifetime_total
        set_lifetime_total(before_m)
        result["message"] += f" Lifetime total kept at {before_m:,} m."

    if result.get("errors", 0) > 0:
        sync_status.record_failure(result.get("message", "Sync reported errors — see logs."))
    else:
        sync_status.record_success(result.get("message", "Sync complete."))

    # Post-sync jobs only if new data arrived
    newly_awarded = []
    if result.get("inserted", 0) > 0:
        try:
            recalculate_all_pbs()
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"PB recalc failed: {e}")
        try:
            newly_awarded = evaluate_badges()
            notify_badges(newly_awarded)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Badge eval failed: {e}")
        try:
            check_and_notify_milestone(before_m, lifetime_meters())
            check_journey_completions()
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Milestone/journey notification check failed: {e}")

    return jsonify({
        "status":         "ok" if not result.get("errors") else "partial",
        "inserted":       result.get("inserted", 0),
        "skipped":        result.get("skipped", 0),
        "errors":         result.get("errors", 0),
        "message":        result.get("message", ""),
        "badges_awarded": newly_awarded,
    })


@tracker_bp.route("/import", methods=["GET", "POST"])
def import_csv_view():
    """
    CSV import — for historical workouts C2's API sync doesn't cover
    (e.g. seasons rowed before the account had API access). Accepts one
    or more Concept2 Logbook season-export CSVs, reuses the same row
    parser as the CLI script (import_csv.py), and skips duplicates by
    C2 Log ID exactly like sync does.
    """
    import io
    from import_csv import import_rows
    from notify import lifetime_meters

    results = None
    if request.method == "POST":
        before_m = lifetime_meters()
        uploads = [f for f in request.files.getlist("csv_files") if f and f.filename]
        results = []
        total_inserted = 0

        empty_stats = {"skipped": 0, "skipped_non_rowing": 0, "skipped_invalid": 0, "skipped_duplicate": 0}

        for upload in uploads:
            if not upload.filename.lower().endswith(".csv"):
                results.append({"filename": upload.filename, "inserted": 0, **empty_stats,
                                 "error": "Not a .csv file — skipped."})
                continue
            try:
                stream = io.TextIOWrapper(upload.stream, encoding="utf-8-sig")
                stats = import_rows(stream)
            except Exception as e:
                db.session.rollback()
                results.append({"filename": upload.filename, "inserted": 0, **empty_stats,
                                 "error": f"Couldn't read this file: {e}"})
                continue

            results.append({"filename": upload.filename, "error": None, **stats})
            total_inserted += stats["inserted"]

        if total_inserted > 0:
            from pb_engine import recalculate_all_pbs
            from badge_engine import evaluate_badges
            from notify import check_and_notify_milestone, notify_badges
            from blueprints.gamification import check_journey_completions

            recalculate_all_pbs()
            notify_badges(evaluate_badges())
            check_and_notify_milestone(before_m, lifetime_meters())
            check_journey_completions()

    return render_template("tracker/import.html", results=results)


def _csv_response(filename, header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _json_response(filename, data):
    response = jsonify(data)
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response


def _db_path():
    return current_app.config["SQLALCHEMY_DATABASE_URI"].replace("sqlite:///", "", 1)


def _backup_dir():
    return os.path.join(os.path.dirname(_db_path()), "backups")


def _list_backups():
    """Restorable backups, newest first — nightly snapshots plus any pre-restore safety copies."""
    backup_dir = _backup_dir()
    if not os.path.isdir(backup_dir):
        return []
    files = sorted(glob.glob(os.path.join(backup_dir, "row_tracker_*.db")), reverse=True)
    return [
        {
            "filename": os.path.basename(f),
            "size_mb":  round(os.path.getsize(f) / (1024 * 1024), 1),
            "mtime":    datetime.fromtimestamp(os.path.getmtime(f)),
            "is_safety": "prerestore" in os.path.basename(f),
        }
        for f in files
    ]


def _sqlite_file_copy(src_path, dest_path):
    """Copy one SQLite file onto another using the online backup API — safe
    even while the destination is open elsewhere, same approach backup.py
    already uses for nightly snapshots."""
    source = sqlite3.connect(src_path)
    dest = sqlite3.connect(dest_path)
    try:
        with dest:
            source.backup(dest)
    finally:
        source.close()
        dest.close()


@tracker_bp.route("/export")
def export_page():
    return render_template("tracker/export.html", backups=_list_backups())


@tracker_bp.route("/export/backup/<filename>")
def download_backup(filename):
    """
    Download a single backup file for offsite storage — the only way to get
    one off the server today is SSH. Same filename validation as restore_backup:
    basename() first so a crafted path can't escape backup_dir, then checked
    against the same prefix/suffix/existence pattern.
    """
    filename = os.path.basename(filename)
    backup_dir = _backup_dir()
    valid = filename.startswith("row_tracker_") and filename.endswith(".db") and os.path.isfile(os.path.join(backup_dir, filename))
    if not valid:
        abort(404)
    return send_from_directory(backup_dir, filename, as_attachment=True)


@tracker_bp.route("/restore", methods=["POST"])
def restore_backup():
    """
    Restore the live database from a chosen nightly backup.

    Destructive, so: the filename is checked against what list_backups()
    would actually show (never a free-text path), and the current live
    data is snapshotted to its own timestamped safety copy first — a
    restore is itself undoable by restoring that safety copy.
    """
    # basename() first so a crafted "../../etc/passwd"-style value can't escape backup_dir.
    filename = os.path.basename(request.form.get("filename", ""))
    backup_dir = _backup_dir()
    src = os.path.join(backup_dir, filename)

    valid = filename.startswith("row_tracker_") and filename.endswith(".db") and os.path.isfile(src)

    if not valid:
        restore_result = {"success": False, "message": "Invalid or missing backup file."}
    else:
        try:
            safety_name = f"row_tracker_prerestore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
            _sqlite_file_copy(_db_path(), os.path.join(backup_dir, safety_name))

            db.session.remove()
            db.engine.dispose()   # drop pooled connections before swapping the file under them
            _sqlite_file_copy(src, _db_path())

            restore_result = {
                "success": True,
                "message": f"Restored from {filename}. Your data from just before this restore "
                           f"was saved as {safety_name}, in case you need to undo this.",
            }
        except Exception as e:
            current_app.logger.error(f"Database restore failed: {e}")
            restore_result = {"success": False, "message": f"Restore failed: {e}"}

    return render_template("tracker/export.html", backups=_list_backups(), restore_result=restore_result)


@tracker_bp.route("/export/workouts.csv")
def export_workouts_csv():
    workouts = _rower().order_by(Workout.workout_date.asc()).all()
    header = [
        "id", "date", "time_seconds", "time_formatted", "distance_meters",
        "avg_pace_seconds", "avg_pace_formatted", "avg_stroke_rate",
        "total_calories", "stroke_count", "heart_rate_max",
        "rest_distance_meters", "rest_time_seconds", "notes", "synced_at",
    ]
    rows = [
        [
            w.id, w.workout_date.isoformat(), w.time_seconds, w.time_formatted,
            w.distance_meters, w.avg_pace_seconds, w.avg_pace_formatted,
            w.avg_stroke_rate, w.total_calories, w.stroke_count, w.heart_rate_max,
            w.rest_distance_meters, w.rest_time_seconds, w.notes or "",
            w.synced_at.isoformat() if w.synced_at else "",
        ]
        for w in workouts
    ]
    filename = f"ergbook-workouts-{date.today().isoformat()}.csv"
    return _csv_response(filename, header, rows)


@tracker_bp.route("/export/workouts.json")
def export_workouts_json():
    workouts = _rower().order_by(Workout.workout_date.asc()).all()
    data = [
        {
            "id":                 w.id,
            "date":               w.workout_date.isoformat(),
            "time_seconds":       w.time_seconds,
            "time_formatted":     w.time_formatted,
            "distance_meters":    w.distance_meters,
            "avg_pace_seconds":   w.avg_pace_seconds,
            "avg_pace_formatted": w.avg_pace_formatted,
            "avg_stroke_rate":    w.avg_stroke_rate,
            "total_calories":     w.total_calories,
            "stroke_count":       w.stroke_count,
            "heart_rate_max":     w.heart_rate_max,
            "rest_distance_meters": w.rest_distance_meters,
            "rest_time_seconds":  w.rest_time_seconds,
            "notes":              w.notes,
            "synced_at":          w.synced_at.isoformat() if w.synced_at else None,
        }
        for w in workouts
    ]
    filename = f"ergbook-workouts-{date.today().isoformat()}.json"
    return _json_response(filename, data)


@tracker_bp.route("/export/pbs.csv")
def export_pbs_csv():
    pbs = PersonalBest.query.order_by(PersonalBest.category.asc()).all()
    header = [
        "category", "value_formatted", "value_seconds", "value_meters",
        "achieved_date", "previous_value", "delta_seconds", "workout_id",
    ]
    rows = [
        [
            pb.category, pb.value_formatted, pb.value_seconds, pb.value_meters,
            pb.achieved_date.isoformat() if pb.achieved_date else "",
            pb.previous_value, pb.delta_seconds, pb.workout_id,
        ]
        for pb in pbs
    ]
    filename = f"ergbook-pbs-{date.today().isoformat()}.csv"
    return _csv_response(filename, header, rows)


@tracker_bp.route("/export/pbs.json")
def export_pbs_json():
    pbs = PersonalBest.query.order_by(PersonalBest.category.asc()).all()
    data = [
        {
            "category":         pb.category,
            "value_formatted":  pb.value_formatted,
            "value_seconds":    pb.value_seconds,
            "value_meters":     pb.value_meters,
            "achieved_date":    pb.achieved_date.isoformat() if pb.achieved_date else None,
            "previous_value":   pb.previous_value,
            "delta_seconds":    pb.delta_seconds,
            "workout_id":       pb.workout_id,
        }
        for pb in pbs
    ]
    filename = f"ergbook-pbs-{date.today().isoformat()}.json"
    return _json_response(filename, data)


@tracker_bp.route("/faq")
def faq():
    return render_template("tracker/faq.html")


@tracker_bp.route("/quickstart")
def quickstart():
    return render_template("tracker/quickstart.html")


@tracker_bp.route("/auth/callback")
def auth_callback():
    """OAuth callback — not needed when using a pre-issued refresh token."""
    return jsonify({"status": "ok", "message": "OAuth callback not required — using pre-issued token."})


@tracker_bp.route("/day/<date_str>")
def day_view(date_str):
    """
    Unified view of a single day — the WOD planned for it, every workout
    actually synced that day, the actual-vs-planned comparison (if the two
    are linked), and any PB achieved. These currently live on four separate
    pages with no connection between them.
    """
    try:
        target = date.fromisoformat(date_str)
    except ValueError:
        abort(404)

    from wod_engine import get_wod_for_date, enrich_wod
    wod_row = get_wod_for_date(target)
    wod = enrich_wod(wod_row) if wod_row else None

    workouts = (
        _rower()
        .filter(Workout.workout_date == target)
        .order_by(Workout.id.asc())
        .all()
    )

    from pb_engine import DISTANCE_CATEGORIES, TIME_CATEGORIES
    pb_order = list(DISTANCE_CATEGORIES) + list(TIME_CATEGORIES)
    pbs = sorted(
        PersonalBest.query.filter(PersonalBest.achieved_date == target).all(),
        key=lambda pb: pb_order.index(pb.category) if pb.category in pb_order else len(pb_order),
    )

    today = date.today()
    return render_template(
        "tracker/day_view.html",
        target_date=target,
        wod=wod,
        workouts=workouts,
        pbs=pbs,
        prev_date=target - timedelta(days=1),
        next_date=target + timedelta(days=1),
        is_today=(target == today),
        is_future=(target > today),
    )


@tracker_bp.route("/api/data/workouts_by_date")
def api_workouts_by_date():
    """Return all workouts for a given date. ?date=YYYY-MM-DD"""
    date_str = request.args.get("date", "")
    try:
        target = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({"error": "Invalid date"}), 400

    workouts = (
        _rower()
        .filter(Workout.workout_date == target)
        .order_by(Workout.id.asc())
        .all()
    )

    def fmt_pace(s):
        if not s: return "—"
        m, sec = divmod(s, 60)
        return f"{m}:{sec:02d}"

    def fmt_time(s):
        if not s: return "—"
        s = int(s)
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"

    return jsonify([
        {
            "id":           w.id,
            "distance_m":   w.distance_meters,
            "distance_km":  round((w.distance_meters or 0) / 1000, 2),
            "time_str":     fmt_time(w.time_seconds),
            "pace_str":     fmt_pace(w.avg_pace_seconds),
            "stroke_rate":  w.avg_stroke_rate,
            "calories":     w.total_calories,
        }
        for w in workouts
    ])
