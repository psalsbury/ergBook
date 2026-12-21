"""
blueprints/gamification.py — Phase 3A + 3B
Hub, badges, virtual journeys (data in journeys_data.py), season challenges.
Phase 3C (versus board) adds to this file next.
"""

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from journeys_data import JOURNEYS, JOURNEYS_BY_KEY
from models import db, Badge, Workout, PersonalBest, Journey, CustomGoal
from badge_engine import evaluate_badges, BADGE_ICONS, get_badge_progress, weekly_avg_meters
from datetime import date, datetime, timedelta
from sqlalchemy import func, extract, or_, and_

gamification_bp = Blueprint("gamification", __name__, url_prefix="/gamification")


# ---------------------------------------------------------------------------
# Route map marker interpolation — shared by all four journeys now that the
# map itself is real (Leaflet + OpenStreetMap tiles, see journey-map.js)
# instead of a hand-tuned SVG illustration. Real maps handle marker
# placement and zoom themselves, so this replaces what used to be a much
# larger SVG-label-collision-avoidance system (fan-out ranks, left/right
# alternation) — none of that applies once waypoints are real lat/lon pins
# on real tiles.
# ---------------------------------------------------------------------------

def _layout_geo_route(waypoints, pct):
    """
    Interpolate the current-position marker's lat/lon between whichever two
    waypoints straddle the current progress percentage — same index-based
    interpolation the old SVG layout used for x/y, just in lat/lon instead.
    Waypoints themselves need no per-route layout; each already carries its
    own real "lat"/"lon".
    """
    n = len(waypoints)
    idx_f = (pct / 100) * (n - 1)
    idx_i = int(idx_f)
    idx_j = min(idx_i + 1, n - 1)
    frac = idx_f - idx_i
    a, b = waypoints[idx_i], waypoints[idx_j]
    marker = {
        "lat": a["lat"] + frac * (b["lat"] - a["lat"]),
        "lon": a["lon"] + frac * (b["lon"] - a["lon"]),
    }
    return waypoints, marker


# ---------------------------------------------------------------------------
# BADGE helpers (Phase 3A — unchanged)
# ---------------------------------------------------------------------------

BADGE_CATEGORIES = {
    "Performance": [
        "sub_2_06_pace", "sub_2_00_pace", "sub_1_55_pace",
        "pb_crusher", "2k_legend", "10k_club", "half_marathon",
    ],
    "Volume": [
        "first_100k", "quarter_million", "half_million",
        "one_million", "century_month",
    ],
    "Consistency": [
        "week_warrior", "iron_month", "streak_30",
    ],
    "Efficiency": [
        "technique_gain", "load_master",
    ],
}

def _get_badges_by_category():
    all_badges = {b.badge_key: b for b in Badge.query.all()}
    categorized = {}
    for category, keys in BADGE_CATEGORIES.items():
        categorized[category] = [all_badges[k] for k in keys if k in all_badges]
    return categorized

def _attach_badge_display(badges):
    """Attach transient .icon / .progress attributes for template rendering.
    Not mapped columns, so nothing is persisted by this."""
    for badge in badges:
        badge.icon = BADGE_ICONS.get(badge.badge_key, "🏅")
        badge.progress = None if badge.earned_date else get_badge_progress(badge.badge_key)

def _get_stale_pbs():
    """PBs due for a retest (90 days - 1 year old).

    Bounded on both ends: under 90 days isn't stale yet, and over a year
    isn't a "nudge" anymore — see PersonalBest.staleness_tier. Without the
    upper bound, every PB on a multi-year account nudges forever, which
    defeats the point of a nudge list.
    """
    today = date.today()
    lower_cutoff = today - timedelta(days=365)
    upper_cutoff = today - timedelta(days=90)
    return PersonalBest.query.filter(
        PersonalBest.achieved_date != None,
        PersonalBest.achieved_date < upper_cutoff,
        PersonalBest.achieved_date >= lower_cutoff,
    ).all()

def _get_gamification_stats():
    from models import lifetime_total
    total_metres = lifetime_total()
    earned_count = Badge.query.filter(Badge.earned_date != None).count()
    total_count  = Badge.query.count()
    return {
        "total_metres":  total_metres,
        "earned_badges": earned_count,
        "total_badges":  total_count,
        "progress_pct":  round((earned_count / total_count * 100) if total_count else 0, 1),
    }


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# SEASON CHALLENGES helpers (Phase 3B)
# ---------------------------------------------------------------------------

def _quarter_bounds(quarters_ago: int = 0):
    """
    (start, end, label) for the quarter `quarters_ago` quarters before the
    current one — 0 is the current (in-progress) quarter, 1 is the last
    completed one, etc. Generalizes what used to be _current_quarter() so
    challenge history can walk backwards through past quarters with the
    same math instead of a second copy of it.
    """
    today = date.today()
    current_q_index = (today.month - 1) // 3   # 0..3
    total = today.year * 4 + current_q_index - quarters_ago
    year, q = divmod(total, 4)
    start = date(year, q * 3 + 1, 1)
    end = date(year, 12, 31) if q == 3 else date(year, q * 3 + 4, 1) - timedelta(days=1)
    label = f"Q{q + 1} {year}"
    return start, end, label


def _current_quarter():
    """Return (start_date, end_date, label) for the current quarter."""
    return _quarter_bounds(0)

def _get_challenges():
    today         = date.today()
    q_start, q_end, q_label = _current_quarter()
    days_in_q     = (q_end - q_start).days + 1
    days_elapsed  = (today - q_start).days + 1
    days_remaining = max((q_end - today).days, 0)

    # ── 1. Quarterly metre target ──────────────────────────────────────────
    # Target: 200,000m per quarter by default (~5 sessions/week at ~10k each); CHALLENGE_QUARTER_METRES in .env changes it
    QUARTER_TARGET = current_app.config.get("CHALLENGE_QUARTER_METRES", 200_000)
    q_metres = db.session.query(func.sum(Workout.total_distance_meters)).filter(Workout.workout_type == "rower",
        Workout.workout_date >= q_start,
        Workout.workout_date <= today,
    ).scalar() or 0
    q_pct = min(round((q_metres / QUARTER_TARGET) * 100, 1), 100)
    q_remaining = max(QUARTER_TARGET - q_metres, 0)
    q_exceeded = q_metres > QUARTER_TARGET
    daily_needed = round(q_remaining / days_remaining) if days_remaining > 0 else 0
    on_pace_daily = round(QUARTER_TARGET / days_in_q)

    # ── 2. PB season — attempt all 8 categories this quarter ──────────────
    PB_CATS = ["100m", "500m", "1000m", "2000m", "5000m", "10000m", "30min", "60min"]
    from pb_engine import attempted_categories
    attempted = attempted_categories(q_start, today)
    pb_season = [
        {"category": cat, "attempted": cat in attempted}
        for cat in PB_CATS
    ]
    pb_attempted_count = len(attempted)

    # ── 3. Consistency challenge — 15 workouts in any 30-day window ───────
    CONSISTENCY_TARGET = current_app.config.get("CHALLENGE_SESSIONS_30_DAYS", 15)
    CONSISTENCY_WINDOW = 30
    cutoff_30 = today - timedelta(days=CONSISTENCY_WINDOW - 1)
    workouts_30 = Workout.query.filter(Workout.workout_type == "rower",
        Workout.workout_date >= cutoff_30,
        Workout.workout_date <= today,
    ).count()
    consistency_pct = min(round((workouts_30 / CONSISTENCY_TARGET) * 100, 1), 100)

    # ── 4. Volume month — current calendar month stretch goal ─────────────
    MONTH_TARGET = current_app.config.get("CHALLENGE_MONTH_METRES", 80_000)
    month_start = today.replace(day=1)
    month_metres = db.session.query(func.sum(Workout.total_distance_meters)).filter(Workout.workout_type == "rower",
        Workout.workout_date >= month_start,
        Workout.workout_date <= today,
    ).scalar() or 0
    month_pct = min(round((month_metres / MONTH_TARGET) * 100, 1), 100)
    month_remaining = max(MONTH_TARGET - month_metres, 0)
    month_exceeded = month_metres > MONTH_TARGET
    month_days_remaining = (
        date(today.year, today.month % 12 + 1, 1) - timedelta(days=1) - today
    ).days if today.month < 12 else (date(today.year, 12, 31) - today).days

    return {
        "q_label":           q_label,
        "q_start":           q_start.strftime("%b %d"),
        "q_end":             q_end.strftime("%b %d, %Y"),
        "days_remaining":    days_remaining,

        "quarter": {
            "target":        QUARTER_TARGET,
            "achieved":      q_metres,
            "pct":           q_pct,
            "remaining":     q_remaining,
            "exceeded":      q_exceeded,
            "overshoot_multiple": round(q_metres / QUARTER_TARGET, 1) if q_exceeded else None,
            "daily_needed":  daily_needed,
            "on_pace_daily": on_pace_daily,
            "on_pace":       q_metres >= round(QUARTER_TARGET * (days_elapsed / days_in_q)),
        },

        "pb_season": {
            "categories":    pb_season,
            "attempted":     pb_attempted_count,
            "total":         len(PB_CATS),
            "pct":           round((pb_attempted_count / len(PB_CATS)) * 100, 1),
        },

        "consistency": {
            "count":         workouts_30,
            "target":        CONSISTENCY_TARGET,
            "window_days":   CONSISTENCY_WINDOW,
            "pct":           consistency_pct,
            "complete":      workouts_30 >= CONSISTENCY_TARGET,
        },

        "volume_month": {
            "target":        MONTH_TARGET,
            "achieved":      month_metres,
            "pct":           month_pct,
            "remaining":     month_remaining,
            "exceeded":      month_exceeded,
            "overshoot_multiple": round(month_metres / MONTH_TARGET, 1) if month_exceeded else None,
            "days_remaining": month_days_remaining,
            "month_name":    today.strftime("%B"),
        },
    }


def challenge_history(n_quarters: int = 4, n_months: int = 6):
    """
    Whether past (completed, not current) quarters and months hit their
    challenge targets. _get_challenges() only ever shows the live, in-
    progress period — once a quarter or month rolls over, whether you hit
    last quarter's 200,000m target used to just vanish, resetting to 0%
    with no record. This runs the same query logic retroactively instead
    of needing a new table, the same way PB progression was built.
    """
    QUARTER_TARGET = current_app.config.get("CHALLENGE_QUARTER_METRES", 200_000)
    MONTH_TARGET   = current_app.config.get("CHALLENGE_MONTH_METRES", 80_000)
    PB_CATS = ["100m", "500m", "1000m", "2000m", "5000m", "10000m", "30min", "60min"]

    quarters = []
    for i in range(1, n_quarters + 1):
        start, end, label = _quarter_bounds(i)
        metres = db.session.query(func.sum(Workout.total_distance_meters)).filter(Workout.workout_type == "rower",
            Workout.workout_date >= start,
            Workout.workout_date <= end,
        ).scalar() or 0
        from pb_engine import attempted_categories
        pb_attempted = len(attempted_categories(start, end))
        quarters.append({
            "label":        label,
            "range":        f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}",
            "metres":       metres,
            "target":       QUARTER_TARGET,
            "pct":          min(round(metres / QUARTER_TARGET * 100, 1), 100),
            "hit":          metres >= QUARTER_TARGET,
            "pb_attempted": pb_attempted,
            "pb_total":     len(PB_CATS),
        })

    today = date.today()
    months = []
    for i in range(1, n_months + 1):
        start = _months_ago_start(today, i)
        end   = _months_ago_start(today, i - 1) - timedelta(days=1)
        metres = db.session.query(func.sum(Workout.total_distance_meters)).filter(Workout.workout_type == "rower",
            Workout.workout_date >= start,
            Workout.workout_date <= end,
        ).scalar() or 0
        months.append({
            "label":  start.strftime("%B %Y"),
            "metres": metres,
            "target": MONTH_TARGET,
            "pct":    min(round(metres / MONTH_TARGET * 100, 1), 100),
            "hit":    metres >= MONTH_TARGET,
        })

    return {"quarters": quarters, "months": months}


# ---------------------------------------------------------------------------
# Journey completion notifications
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Routes — Phase 3A (unchanged)
# ---------------------------------------------------------------------------

@gamification_bp.route("/")
def hub():
    stats          = _get_gamification_stats()
    by_category    = _get_badges_by_category()
    stale_pbs      = _get_stale_pbs()
    recent_cutoff  = date.today() - timedelta(days=30)
    recently_earned = Badge.query.filter(
        Badge.earned_date != None,
        Badge.earned_date >= recent_cutoff
    ).order_by(Badge.earned_date.desc()).all()
    for badge_list in by_category.values():
        _attach_badge_display(badge_list)
    _attach_badge_display(recently_earned)
    journeys_active = [j for j in _all_journeys() if j["active"]]
    challenges     = _get_challenges()
    versus         = _get_versus_data()

    from goals_engine import active_goals, goal_progress
    goals = [(g, goal_progress(g)) for g in active_goals() if not g.achieved_date][:4]

    return render_template(
        "gamification/hub.html",
        stats=stats,
        by_category=by_category,
        stale_pbs=stale_pbs,
        recently_earned=recently_earned,
        journeys_active=journeys_active,
        challenges=challenges,
        versus=versus,
        goals=goals,
        active_page="gamification",
        today=date.today(),
    )


@gamification_bp.route("/badges")
def badges():
    by_category = _get_badges_by_category()
    for badge_list in by_category.values():
        _attach_badge_display(badge_list)
    stats       = _get_gamification_stats()
    return render_template(
        "gamification/badges.html",
        by_category=by_category,
        stats=stats,
        active_page="gamification",
    )


# ---------------------------------------------------------------------------
# Routes — Phase 3B
# ---------------------------------------------------------------------------


@gamification_bp.route("/challenges")
def challenges():
    """Season challenges — full page view."""
    data = _get_challenges()
    history = challenge_history()
    return render_template(
        "gamification/challenges.html",
        challenges=data,
        history=history,
        active_page="gamification",
    )


@gamification_bp.route("/goals", methods=["GET", "POST"])
def goals():
    """Custom goals — every other target in the app is hardcoded; this lets
    the user set their own (distance-by-deadline, or a PB-pace target)."""
    from flask import redirect, request
    from goals_engine import create_goal, active_goals, goal_progress, parse_time_str, PB_CATEGORY_CHOICES
    from pb_engine import DISTANCE_CATEGORIES

    if request.method == "POST":
        goal_type = request.form.get("goal_type", "").strip()
        label     = request.form.get("label", "").strip()[:200]
        deadline_raw = request.form.get("deadline", "").strip()
        deadline  = date.fromisoformat(deadline_raw) if deadline_raw else None

        if goal_type == "distance":
            try:
                target_value = int(request.form.get("target_metres", "").strip())
            except ValueError:
                target_value = None
            if label and target_value and target_value > 0:
                create_goal("distance", label, target_value, deadline=deadline)
        elif goal_type == "pb_pace":
            pb_category = request.form.get("pb_category", "").strip()
            if pb_category in PB_CATEGORY_CHOICES:
                if pb_category in DISTANCE_CATEGORIES:
                    target_value = parse_time_str(request.form.get("target_time", ""))
                else:
                    try:
                        target_value = int(request.form.get("target_metres_pace", "").strip())
                    except ValueError:
                        target_value = None
                if label and target_value and target_value > 0:
                    create_goal("pb_pace", label, target_value, pb_category=pb_category, deadline=deadline)

        return redirect("/gamification/goals")

    goals_with_progress = [(g, goal_progress(g)) for g in active_goals()]
    return render_template(
        "gamification/goals.html",
        goals=goals_with_progress,
        pb_categories=PB_CATEGORY_CHOICES,
        distance_categories=DISTANCE_CATEGORIES,
        active_page="gamification",
    )


@gamification_bp.route("/goals/<int:goal_id>/archive", methods=["POST"])
def archive_goal(goal_id):
    from flask import redirect
    goal = db.get_or_404(CustomGoal, goal_id)
    goal.archived = True
    db.session.commit()
    return redirect("/gamification/goals")


@gamification_bp.route("/goals/<int:goal_id>/delete", methods=["POST"])
def delete_goal(goal_id):
    from flask import redirect
    goal = db.get_or_404(CustomGoal, goal_id)
    db.session.delete(goal)
    db.session.commit()
    return redirect("/gamification/goals")


@gamification_bp.route("/api/challenges")
def api_challenges():
    """JSON challenges data."""
    return jsonify(_get_challenges())


# ---------------------------------------------------------------------------
# Routes — Phase 3A API (unchanged)
# ---------------------------------------------------------------------------

@gamification_bp.route("/api/badges/check", methods=["POST"])
def check_badges():
    try:
        newly_awarded = evaluate_badges()
        if newly_awarded:
            from notify import notify_badges
            notify_badges(newly_awarded)
        return jsonify({
            "status":        "ok",
            "newly_awarded": newly_awarded,
            "count":         len(newly_awarded),
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@gamification_bp.route("/api/badges", methods=["GET"])
def api_badges():
    badges = Badge.query.order_by(Badge.earned_date.desc().nullslast()).all()
    return jsonify([{
        "badge_key":   b.badge_key,
        "badge_name":  b.badge_name,
        "badge_desc":  b.badge_desc,
        "earned_date": b.earned_date.isoformat() if b.earned_date else None,
        "is_earned":   b.is_earned,
        "workout_id":  b.workout_id,
    } for b in badges])


# ---------------------------------------------------------------------------
# VERSUS BOARD helpers (Phase 3C)
# ---------------------------------------------------------------------------

def _window_stats(start, end):
    """Compute all versus metrics for a given date window."""
    workouts = Workout.query.filter(
        Workout.workout_date >= start,
        Workout.workout_date <= end,
        Workout.workout_type == "rower",
    ).all()

    if not workouts:
        return None

    total_metres    = sum(w.distance_meters or 0 for w in workouts)
    count           = len(workouts)
    days_in_window  = (end - start).days + 1
    weeks_in_window = days_in_window / 7

    paces = [w.avg_pace_seconds for w in workouts if w.avg_pace_seconds]
    rates = [w.avg_stroke_rate  for w in workouts if w.avg_stroke_rate]
    times = [w.time_seconds     for w in workouts if w.time_seconds]

    best_pace = min(paces) if paces else None
    avg_spm   = round(sum(rates) / len(rates)) if rates else None
    avg_len_s = round(sum(times) / len(times)) if times else None

    # Best 2k in window — exact 2000m workouts by best pace
    two_k = [w for w in workouts if w.distance_meters == 2000 and w.time_seconds and not w.is_interval]
    best_2k = min(two_k, key=lambda w: w.time_seconds).time_seconds if two_k else None

    def fmt_pace(s):
        if s is None: return None
        m, sec = divmod(s, 60)
        return f"{m}:{sec:02d}"

    def fmt_time(s):
        if s is None: return None
        m, sec = divmod(int(s), 60)
        return f"{m}:{sec:02d}"

    return {
        "total_metres":    total_metres,
        "total_km":        round(total_metres / 1000, 1),
        "count":           count,
        "avg_per_week":    round(count / weeks_in_window, 1),
        "best_pace_s":     best_pace,
        "best_pace_str":   fmt_pace(best_pace),
        "best_2k_s":       best_2k,
        "best_2k_str":     fmt_time(best_2k),
        "avg_spm":         avg_spm,
        "avg_length_s":    avg_len_s,
        "avg_length_str":  fmt_time(avg_len_s),
    }


def _months_ago_start(d: date, n: int) -> date:
    """First day of the calendar month that is `n` months before `d`'s month."""
    total = (d.year * 12 + (d.month - 1)) - n
    year, month = divmod(total, 12)
    return date(year, month + 1, 1)


def _get_versus_data():
    today = date.today()

    # Window boundaries — each window is exactly one calendar month, offset
    # by calendar months (not a fixed day count, which drifts across months
    # of different lengths and previously left "3 months ago" spanning a
    # 3-month range and "12 months ago" only ~4-5 months back).
    this_month_start  = today.replace(day=1)
    last_month_start  = _months_ago_start(today, 1)
    last_month_end    = this_month_start - timedelta(days=1)
    three_months_ago_start = _months_ago_start(today, 3)
    three_months_ago_end   = _months_ago_start(today, 2) - timedelta(days=1)
    twelve_months_ago_start = _months_ago_start(today, 12)
    twelve_months_ago_end   = _months_ago_start(today, 11) - timedelta(days=1)

    windows = {
        "this_month":       _window_stats(this_month_start,       today),
        "last_month":       _window_stats(last_month_start,       last_month_end),
        "three_months_ago": _window_stats(three_months_ago_start, three_months_ago_end),
        "twelve_months_ago":_window_stats(twelve_months_ago_start,twelve_months_ago_end),
    }

    # Labels for display
    labels = {
        "this_month":        today.strftime("%B"),
        "last_month":        last_month_start.strftime("%B"),
        "three_months_ago":  three_months_ago_start.strftime("%b '%y"),
        "twelve_months_ago": twelve_months_ago_start.strftime("%b '%y"),
    }

    # Build rows for the comparison table
    # Each row: metric key, label, format hint, lower_is_better flag
    METRICS = [
        ("total_metres",   "Total Metres",        "metres",  False),
        ("count",          "Workouts",             "int",     False),
        ("avg_per_week",   "Avg / Week",           "decimal", False),
        ("best_pace_s",    "Best 500m Pace",       "pace",    True),
        ("best_2k_s",      "Best 2k Time",         "time",    True),
        ("avg_spm",        "Avg Stroke Rate",      "int",     True),
        ("avg_length_s",   "Avg Workout Length",   "time",    False),
    ]

    # Display value keys (pre-formatted strings where available)
    DISPLAY_KEYS = {
        "total_metres":   "total_metres",
        "count":          "count",
        "avg_per_week":   "avg_per_week",
        "best_pace_s":    "best_pace_str",
        "best_2k_s":      "best_2k_str",
        "avg_spm":        "avg_spm",
        "avg_length_s":   "avg_length_str",
    }

    col_order = ["this_month", "last_month", "three_months_ago", "twelve_months_ago"]

    rows = []
    for metric_key, metric_label, fmt, lower_is_better in METRICS:
        cells = {}
        ref_val = None  # compare all others against this_month
        this_val = (windows["this_month"] or {}).get(metric_key)

        for col in col_order:
            w = windows[col]
            if w is None:
                cells[col] = {"raw": None, "display": "—", "delta": None}
                continue

            raw = w.get(metric_key)
            display_key = DISPLAY_KEYS[metric_key]
            display = w.get(display_key)

            # Format metres with commas
            if fmt == "metres" and isinstance(display, int):
                display = f"{display:,}"

            # Delta of THIS column vs this_month (skip for this_month itself).
            # diff is "this column's value minus this month's value": a
            # positive diff means the column outperformed this month on a
            # higher-is-better metric. Previously computed the other way
            # around (this_month minus raw), which inverted every label —
            # e.g. a past month with far more metres than the partial
            # current month was marked "worse than this month".
            delta = None
            if col != "this_month" and this_val is not None and raw is not None:
                diff = raw - this_val
                if lower_is_better:
                    delta = "better" if diff < 0 else ("worse" if diff > 0 else "same")
                else:
                    delta = "better" if diff > 0 else ("worse" if diff < 0 else "same")

            cells[col] = {"raw": raw, "display": display, "delta": delta}

        rows.append({
            "label":  metric_label,
            "metric": metric_key,
            "cells":  cells,
        })

    return {
        "windows":   windows,
        "labels":    labels,
        "col_order": col_order,
        "rows":      rows,
    }


# ---------------------------------------------------------------------------
# Routes — Phase 3C
# ---------------------------------------------------------------------------

@gamification_bp.route("/versus")
def versus():
    """You vs. Past You leaderboard."""
    data = _get_versus_data()
    return render_template(
        "gamification/versus.html",
        versus=data,
        active_page="gamification",
    )


@gamification_bp.route("/api/versus")
def api_versus():
    """JSON versus data."""
    data = _get_versus_data()
    # Strip non-serialisable keys for JSON
    return jsonify({
        "labels":    data["labels"],
        "col_order": data["col_order"],
        "rows": [
            {
                "label":  r["label"],
                "metric": r["metric"],
                "cells":  {
                    col: {"display": r["cells"][col]["display"], "delta": r["cells"][col]["delta"]}
                    for col in data["col_order"]
                }
            }
            for r in data["rows"]
        ]
    })


# ---------------------------------------------------------------------------
# VIRTUAL JOURNEYS: data-driven (see journeys_data.py)
# ---------------------------------------------------------------------------

def _marker_at(waypoints, position_km):
    """Lat/lon of 'you are here': straight-line interpolation between the two
    waypoints either side of the distance travelled. None if there is no map."""
    if not waypoints or "lat" not in waypoints[0]:
        return None
    for a, b in zip(waypoints, waypoints[1:]):
        if position_km <= b["km"]:
            span = (b["km"] - a["km"]) or 1
            frac = max(0.0, min(1.0, (position_km - a["km"]) / span))
            return {"lat": a["lat"] + frac * (b["lat"] - a["lat"]),
                    "lon": a["lon"] + frac * (b["lon"] - a["lon"])}
    return {"lat": waypoints[-1]["lat"], "lon": waypoints[-1]["lon"]}


def journey_metres(journey):
    """Rower metres that count toward a journey: everything on later days, plus
    workouts on the start day that began at or after the moment Start was pressed
    (a row finished before you click Start does not count). Same-day rows with no
    recorded time (CSV import) and journeys started before start times were kept
    count from the start of the day, as before."""
    if journey.started_at is None:
        after = Workout.workout_date >= journey.start_date
    else:
        after = or_(
            Workout.workout_date > journey.start_date,
            and_(Workout.workout_date == journey.start_date,
                 or_(Workout.started_at.is_(None), Workout.started_at >= journey.started_at)),
        )
    return db.session.query(func.sum(Workout.total_distance_meters)).filter(
        after, Workout.workout_type == "rower",
    ).scalar() or 0


def _journey_data(key):
    """Progress for one journey, counted from its latest start date only."""
    spec = JOURNEYS_BY_KEY[key]
    total_km, total_m = spec["total_km"], spec["total_m"]
    wps = spec["waypoints"]
    base = {
        "key": key, "name": spec["name"], "icon": spec["icon"], "banner": spec["banner"],
        "blurb": spec["blurb"], "story": spec["story"], "scene": spec["scene"],
        "vehicle": spec["vehicle"], "has_map": spec["map"], "total_km": total_km,
    }
    journey = Journey.query.filter_by(route_key=key).order_by(Journey.id.desc()).first()

    if not journey:
        return {**base,
            "active": False, "complete": False, "start_date": None, "completed_date": None,
            "position_km": 0, "pct": 0, "remaining_km": total_km, "remaining_m": total_m,
            "waypoints": [{**w, "passed": False} for w in wps], "marker": _marker_at(wps, 0),
            "last_passed": None, "next_waypoint": wps[1] if len(wps) > 1 else None,
            "eta": None, "weekly_avg_km": 0, "journey_metres": 0}

    journey_m = journey_metres(journey)

    position_km = min(journey_m / 1000, total_km)
    pct = min(round(journey_m / total_m * 100, 2), 100)

    if journey_m >= total_m and not journey.completed:
        journey.completed = True
        journey.completed_date = date.today()
        db.session.commit()

    waypoints, last_passed, next_wp = [], None, None
    for wp in wps:
        passed = position_km >= wp["km"]
        if passed:
            last_passed = wp
        elif next_wp is None:
            next_wp = wp
        waypoints.append({**wp, "passed": passed})

    weekly_avg_m = weekly_avg_meters()
    remaining_m = max(total_m - journey_m, 0)
    eta = (date.today() + timedelta(weeks=remaining_m / weekly_avg_m)) if weekly_avg_m > 0 and remaining_m > 0 else None

    return {**base,
        "active": not journey.completed, "complete": bool(journey.completed),
        "start_date": journey.start_date.isoformat(),
        "completed_date": journey.completed_date.isoformat() if journey.completed_date else None,
        "journey_metres": journey_m, "position_km": round(position_km, 1), "pct": pct,
        "remaining_km": round(total_km - position_km, 1), "remaining_m": remaining_m,
        "waypoints": waypoints, "marker": _marker_at(wps, position_km),
        "last_passed": last_passed, "next_waypoint": next_wp,
        "eta": eta.isoformat() if eta else None, "weekly_avg_km": round(weekly_avg_m / 1000, 1)}


def lifetime_ladder():
    """How the user's whole rowing history (lifetime metres, as Concept2 counts
    them) compares with every journey: laps completed, and progress into the next lap.
    Independent of any journey the user has started."""
    from models import lifetime_total
    total_m = lifetime_total()
    rows = []
    for spec in JOURNEYS:
        laps, rem = divmod(total_m, spec["total_m"])
        rows.append({
            "key": spec["key"], "name": spec["name"], "icon": spec["icon"], "total_km": spec["total_km"],
            "laps": int(laps), "done": laps >= 1,
            "pct": round(rem / spec["total_m"] * 100, 1) if laps else round(total_m / spec["total_m"] * 100, 1),
            "to_go_km": round((spec["total_m"] - rem) / 1000, 1),
        })
    reached = [r for r in rows if r["done"]]
    nxt = next((r for r in rows if not r["done"]), None)
    return {"total_m": total_m, "total_km": round(total_m / 1000, 1), "rows": rows,
            "done_count": len(reached), "biggest": reached[-1] if reached else None, "next": nxt}


def _all_journeys():
    return [_journey_data(j["key"]) for j in JOURNEYS]


def check_journey_completions():
    """
    Check every active journey for completion, emailing for any that just
    finished. _journey_data() flips journey.completed to True (and commits)
    when the distance is reached, so this reuses that single source of truth.
    Call after a sync that inserted new workouts; safe to call anytime.
    """
    from notify import notify_journey_complete

    for spec in JOURNEYS:
        key = spec["key"]
        journey = Journey.query.filter_by(route_key=key, completed=False).order_by(Journey.id.desc()).first()
        if not journey:
            continue
        _journey_data(key)
        if journey.completed:
            notify_journey_complete(key, journey)


@gamification_bp.route("/journeys")
def journeys():
    """All journeys: short quick wins first, epics last."""
    return render_template("gamification/journeys.html", journeys=_all_journeys(),
                           ladder=lifetime_ladder(), active_page="gamification")


@gamification_bp.route("/journey/<key>")
def journey_page(key):
    if key not in JOURNEYS_BY_KEY:
        abort(404)
    return render_template("gamification/journey.html", j=_journey_data(key), active_page="gamification")


@gamification_bp.route("/journey/<key>/start", methods=["POST"])
def journey_start(key):
    """Start (or restart) a journey from today."""
    if key not in JOURNEYS_BY_KEY:
        abort(404)
    existing = Journey.query.filter_by(route_key=key, completed=False).first()
    if existing:
        existing.completed = True
        existing.completed_date = date.today()
    db.session.add(Journey(route_key=key, start_date=date.today(), started_at=datetime.now().replace(microsecond=0), completed=False))
    db.session.commit()
    return redirect(url_for("gamification.journey_page", key=key))


@gamification_bp.route("/api/journey/<key>")
def api_journey(key):
    if key not in JOURNEYS_BY_KEY:
        abort(404)
    return jsonify(_journey_data(key))


@gamification_bp.route("/api/journeys")
def api_journeys():
    """Compact list for the dashboard: every journey with its progress and page URL."""
    out = []
    for j in _all_journeys():
        out.append({k: j[k] for k in ("key", "name", "icon", "active", "complete", "pct", "total_km")}
                   | {"url": url_for("gamification.journey_page", key=j["key"])})
    return jsonify(out)
