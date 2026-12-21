"""
SQLAlchemy ORM models for Ergbook.
All three builds share this single database file.
Builds 2 and 3 add tables only — never modify Build 1 tables.
"""

from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from sqlalchemy.ext.hybrid import hybrid_property

db = SQLAlchemy()


def utcnow() -> datetime:
    """Current UTC time as a naive datetime (what the DB columns hold)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Workout(db.Model):
    """
    Build 1 core table.
    C2 workout ID is used as PK to prevent duplicate syncs.
    CSV import and future API sync both write to this table.
    """
    __tablename__ = "workouts"

    id                = db.Column(db.Integer, primary_key=True)   # C2 Log ID
    workout_date      = db.Column(db.Date, nullable=False, index=True)
    started_at        = db.Column(db.DateTime, nullable=True)     # local start time from the C2 'date' (e.g. 2026-12-21 08:15:00); NULL for CSV rows, which only carry a date
    workout_type      = db.Column(db.Text, nullable=False, default="rower")
    time_seconds      = db.Column(db.Integer)                     # work-interval time only — drives pace/PBs, never mixed with rest
    rest_time_seconds = db.Column(db.Integer, nullable=True)      # time spent on rest-interval rowing (C2 "rest_time"); NULL = unknown, 0 = confirmed no rest
    distance_meters   = db.Column(db.Integer)                     # work-interval distance only — drives pace/PBs, never mixed with rest
    rest_distance_meters = db.Column(db.Integer, nullable=True)   # light rowing between intervals (C2 "rest_distance"); NULL = unknown (CSV import / no raw_json), 0 = confirmed no rest
    avg_pace_seconds  = db.Column(db.Integer)                     # 500m split in seconds
    avg_stroke_rate   = db.Column(db.Integer)
    total_calories    = db.Column(db.Integer)
    stroke_count      = db.Column(db.Integer, nullable=True)      # total strokes, whole session — C2 doesn't split this by work/rest like distance/time
    heart_rate_max    = db.Column(db.Integer, nullable=True)      # peak HR for the session (C2 "heart_rate.max"); NULL = no HR strap worn / no data
    stroke_data       = db.Column(db.JSON, nullable=True)         # per-stroke array, fetched on demand; NULL until first detail-page view
    raw_json          = db.Column(db.JSON, nullable=True)         # full API payload; NULL from CSV
    notes             = db.Column(db.Text, nullable=True)         # free-text user annotation, editable on the detail page; NULL until first note
    synced_at         = db.Column(db.DateTime, default=utcnow)

    # Relationships
    personal_bests    = db.relationship("PersonalBest", back_populates="workout")
    wod_completions   = db.relationship("WodHistory", back_populates="actual_workout")
    badges            = db.relationship("Badge", back_populates="workout")

    def __repr__(self):
        return f"<Workout id={self.id} date={self.workout_date} dist={self.distance_meters}m>"

    @hybrid_property
    def total_distance_meters(self):
        """Work distance plus any rest-interval distance — the real distance rowed.
        Used for lifetime/volume totals (badges, journeys, challenges); never for
        pace or PBs, which stay work-only so rest doesn't dilute effort pace."""
        return (self.distance_meters or 0) + (self.rest_distance_meters or 0)

    @total_distance_meters.expression
    def total_distance_meters(cls):
        return func.coalesce(cls.distance_meters, 0) + func.coalesce(cls.rest_distance_meters, 0)

    @hybrid_property
    def total_time_seconds(self):
        """Work time plus any rest-interval time — real time spent rowing.
        Used for lifetime totals; never for pace or PBs, which stay work-only."""
        return (self.time_seconds or 0) + (self.rest_time_seconds or 0)

    @total_time_seconds.expression
    def total_time_seconds(cls):
        return func.coalesce(cls.time_seconds, 0) + func.coalesce(cls.rest_time_seconds, 0)

    @property
    def time_tenths(self):
        """Work time in tenths of a second (C2's native precision) when the raw
        result is available, else whole seconds x 10. time_seconds is rounded,
        so two pieces a few tenths apart look identical without this."""
        raw = self.raw_json if isinstance(self.raw_json, dict) else {}
        t = raw.get("time")
        if isinstance(t, (int, float)) and t > 0:
            return int(t)
        return self.time_seconds * 10 if self.time_seconds else None

    @property
    def is_interval(self):
        """True for interval/variable pieces. Their distance and time are the
        *sum of the work intervals*, so 4x500m shows as a 2000m piece and must
        never count as a 2k test or a 30:00 piece. CSV rows carry no workout
        type, so they are treated as single pieces."""
        raw = self.raw_json if isinstance(self.raw_json, dict) else {}
        wtype = str(raw.get("workout_type") or "")
        if "interval" in wtype.lower():
            return True
        return bool(self.rest_distance_meters) or bool(self.rest_time_seconds)

    @property
    def avg_pace_formatted(self):
        """Return average pace as m:ss string."""
        if self.avg_pace_seconds is None:
            return "—"
        m, s = divmod(self.avg_pace_seconds, 60)
        return f"{m}:{s:02d}"

    @property
    def time_formatted(self):
        """Return elapsed time as h:mm:ss or m:ss string."""
        if self.time_seconds is None:
            return "—"
        total = int(self.time_seconds)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"


class AppSetting(db.Model):
    """Small key/value store for settings changed from the web pages."""
    __tablename__ = "app_settings"

    key   = db.Column(db.Text, primary_key=True)
    value = db.Column(db.Text, nullable=True)


def get_setting(key: str, default=None):
    row = db.session.get(AppSetting, key)
    return row.value if row is not None and row.value not in (None, "") else default


def set_setting(key: str, value) -> None:
    """Store (or, with None/"", remove) a setting made on the Setup page."""
    row = db.session.get(AppSetting, key)
    if value in (None, ""):
        if row is not None:
            db.session.delete(row)
    else:
        if row is None:
            row = AppSetting(key=key)
            db.session.add(row)
        row.value = str(value)
    db.session.commit()


LIFETIME_OFFSET_KEY = "lifetime_offset_meters"


def lifetime_offset() -> int:
    """Catch-up metres: rowing counted on the Concept2 logbook that the API
    doesn't return (a starting total entered on the C2 profile)."""
    row = db.session.get(AppSetting, LIFETIME_OFFSET_KEY)
    try:
        return max(0, int(row.value)) if row and row.value else 0
    except ValueError:
        return 0


def workout_meters() -> int:
    """Metres (work + rest) across every machine synced/imported (rower, SkiErg, BikeErg), without the offset."""
    return db.session.query(func.sum(Workout.total_distance_meters)).scalar() or 0


def lifetime_total() -> int:
    """Lifetime metres as Concept2 counts them: all workouts plus catch-up metres."""
    return workout_meters() + lifetime_offset()


def set_lifetime_total(target: int) -> int:
    """Store the offset that makes lifetime_total() equal `target`. Returns the offset."""
    offset = max(0, int(target) - workout_meters())
    row = db.session.get(AppSetting, LIFETIME_OFFSET_KEY)
    if row is None:
        row = AppSetting(key=LIFETIME_OFFSET_KEY)
        db.session.add(row)
    row.value = str(offset)
    db.session.commit()
    return offset


class DeletedWorkout(db.Model):
    """
    Tombstone for a workout the user deleted (e.g. a bad or duplicated sync).
    Sync and CSV import skip these C2 IDs so the row isn't re-imported.
    """
    __tablename__ = "deleted_workouts"

    id         = db.Column(db.Integer, primary_key=True)          # the C2 Log ID that was deleted
    deleted_at = db.Column(db.DateTime, default=utcnow)


class PersonalBest(db.Model):
    """
    Build 1. One row per PB category. Recalculated after every sync.
    Fixed-distance categories store time in value_seconds.
    Time-based categories store elapsed seconds in value_seconds and metres in value_meters.
    """
    __tablename__ = "personal_bests"

    id             = db.Column(db.Integer, primary_key=True, autoincrement=True)
    category       = db.Column(db.Text, nullable=False)           # e.g. '2000m', '30min'
    value_seconds  = db.Column(db.Integer)                        # best time or elapsed time
    value_tenths   = db.Column(db.Integer, nullable=True)         # same time in tenths of a second, when known
    value_meters   = db.Column(db.Integer, nullable=True)         # best distance (time pieces)
    workout_id     = db.Column(db.Integer, db.ForeignKey("workouts.id"))
    achieved_date  = db.Column(db.Date)
    previous_value = db.Column(db.Integer, nullable=True)         # prior PB for delta display

    workout        = db.relationship("Workout", back_populates="personal_bests")

    def __repr__(self):
        return f"<PersonalBest category={self.category} value={self.value_seconds}s>"

    @property
    def value_formatted(self):
        """Return PB value as m:ss for distance pieces, or metres for time pieces."""
        if self.value_seconds is None:
            return "—"
        if self.value_meters is not None:
            return f"{self.value_meters:,}m"
        if self.value_tenths:
            m, t = divmod(self.value_tenths, 600)
            return f"{m}:{t // 10:02d}.{t % 10}"
        m, s = divmod(self.value_seconds, 60)
        return f"{m}:{s:02d}"

    @property
    def delta_seconds(self):
        """Improvement over previous PB (positive = faster/further)."""
        if self.previous_value is None or self.value_seconds is None:
            return None
        return self.previous_value - self.value_seconds

    @property
    def days_since_achieved(self):
        if self.achieved_date is None:
            return None
        return (utcnow().date() - self.achieved_date).days

    @property
    def staleness_tier(self):
        """0 = fresh, 1 = due for a retest (90d-1yr), 2 = long overdue (1yr+).

        Replaces a single is_stale (>90 days) flag: on accounts with years
        of history, every PB cleared 90 days, so one amber badge stopped
        distinguishing anything. Tier 2 gets a quiet informational note
        instead of the "time to test" alarm treatment, which stays reserved
        for PBs that recently went stale.
        """
        d = self.days_since_achieved
        if d is None or d <= 90:
            return 0
        if d <= 365:
            return 1
        return 2


class WodHistory(db.Model):
    """Build 2. One row per generated WOD."""
    __tablename__ = "wod_history"

    id                 = db.Column(db.Integer, primary_key=True, autoincrement=True)
    generated_date     = db.Column(db.Date, nullable=False, index=True)
    wod_type           = db.Column(db.Text)                       # steady_state / interval / threshold / long / test
    wod_json           = db.Column(db.JSON)                       # full WOD structure
    completed          = db.Column(db.Boolean, default=False)
    actual_workout_id  = db.Column(db.Integer, db.ForeignKey("workouts.id"), nullable=True)

    actual_workout     = db.relationship("Workout", back_populates="wod_completions")

    def __repr__(self):
        return f"<WodHistory date={self.generated_date} type={self.wod_type} completed={self.completed}>"


class Badge(db.Model):
    """Build 3. One row per badge definition. earned_date=None means not yet earned."""
    __tablename__ = "badges"

    id           = db.Column(db.Integer, primary_key=True, autoincrement=True)
    badge_key    = db.Column(db.Text, unique=True, nullable=False)
    badge_name   = db.Column(db.Text, nullable=False)
    badge_desc   = db.Column(db.Text)
    earned_date  = db.Column(db.Date, nullable=True)              # None = locked
    workout_id   = db.Column(db.Integer, db.ForeignKey("workouts.id"), nullable=True)

    workout      = db.relationship("Workout", back_populates="badges")

    def __repr__(self):
        status = "earned" if self.earned_date else "locked"
        return f"<Badge key={self.badge_key} {status}>"

    @property
    def is_earned(self):
        return self.earned_date is not None


class Journey(db.Model):
    """
    Build 3B+. One row per journey attempt.
    Metres counted from start_date forward only.
    Only one journey per route_key can be active at a time.
    """
    __tablename__ = "journeys"

    id          = db.Column(db.Integer, primary_key=True, autoincrement=True)
    route_key   = db.Column(db.Text, nullable=False)          # a key from journeys_data.py, e.g. "channel"
    start_date  = db.Column(db.Date, nullable=False)
    started_at  = db.Column(db.DateTime, nullable=True)           # exact moment Start was pressed; only workouts begun after it count. NULL on journeys started before 0.49.0 (whole start day counts)
    completed   = db.Column(db.Boolean, default=False)
    completed_date = db.Column(db.Date, nullable=True)

    def __repr__(self):
        status = "complete" if self.completed else "active"
        return f"<Journey route={self.route_key} started={self.start_date} [{status}]>"


class CustomGoal(db.Model):
    """
    A user-defined target, since every goal elsewhere in the app (quarterly
    distance, badge thresholds, journey lengths) is hardcoded. Two types:
    "distance" (row N metres by an optional deadline, counted from
    start_date forward) and "pb_pace" (hit a target time/distance for one
    PB category by an optional deadline). Progress and ETA are computed
    live in goals_engine.py, the same pattern already used for badges and
    journeys — no snapshot/history table needed.
    """
    __tablename__ = "custom_goals"

    id            = db.Column(db.Integer, primary_key=True, autoincrement=True)
    goal_type     = db.Column(db.Text, nullable=False)          # "distance" or "pb_pace"
    label         = db.Column(db.Text, nullable=False)          # user's own description
    target_value  = db.Column(db.Integer, nullable=False)       # metres (distance) or seconds/metres (pb_pace, category-dependent)
    pb_category   = db.Column(db.Text, nullable=True)           # only for goal_type == "pb_pace"
    deadline      = db.Column(db.Date, nullable=True)
    start_date    = db.Column(db.Date, nullable=False)          # distance goals count from here forward
    created_at    = db.Column(db.DateTime, default=utcnow)
    achieved_date = db.Column(db.Date, nullable=True)            # set once hit, then treated as complete
    archived      = db.Column(db.Boolean, default=False)         # dismissed without deleting

    def __repr__(self):
        status = "achieved" if self.achieved_date else "active"
        return f"<CustomGoal {self.goal_type} target={self.target_value} [{status}]>"


class SyncStatus(db.Model):
    """
    Singleton row (there's only ever one, since this is a single-user app)
    tracking the last sync attempt/success/failure — powers the Dashboard's
    "last synced" indicator and lets scheduled jobs tell a genuine failure
    apart from a quiet night with nothing new. Updated by both the nightly
    scheduler and the manual /sync route.
    """
    __tablename__ = "sync_status"

    id               = db.Column(db.Integer, primary_key=True)
    last_attempt_at  = db.Column(db.DateTime)
    last_success_at  = db.Column(db.DateTime)
    last_result      = db.Column(db.Text, nullable=True)   # human-readable summary of the last successful run
    last_error       = db.Column(db.Text, nullable=True)   # cleared on the next success

    def __repr__(self):
        state = "error" if self.last_error else "ok"
        return f"<SyncStatus last_attempt={self.last_attempt_at} [{state}]>"
