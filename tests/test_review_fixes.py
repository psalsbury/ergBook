"""Regression tests for bugs found in the Row Tracker review."""
from datetime import date, timedelta
from unittest.mock import patch


def test_interval_piece_is_not_a_2k_pb(app_ctx, make_workout):
    from models import db
    from pb_engine import recalculate_all_pbs
    from models import PersonalBest
    real = make_workout(id=1, distance_meters=2000, time_seconds=450)
    fake = make_workout(id=2, distance_meters=2000, time_seconds=400, rest_distance_meters=300)
    fake.raw_json = {"workout_type": "FixedDistanceInterval", "time": 4000}
    db.session.commit()
    recalculate_all_pbs()
    assert PersonalBest.query.filter_by(category="2000m").one().workout_id == 1


def test_stale_interval_pb_is_replaced_on_recalc(app_ctx, make_workout):
    from models import db, PersonalBest
    from pb_engine import recalculate_all_pbs
    make_workout(id=1, distance_meters=2000, time_seconds=450)
    fake = make_workout(id=2, distance_meters=2000, time_seconds=400, rest_distance_meters=300)
    db.session.add(PersonalBest(category="2000m", value_seconds=400, workout_id=2,
                                achieved_date=date.today()))
    db.session.commit()
    recalculate_all_pbs()
    assert PersonalBest.query.filter_by(category="2000m").one().workout_id == 1


def test_pb_tie_on_whole_seconds_uses_tenths(app_ctx, make_workout):
    from models import db, PersonalBest
    from pb_engine import recalculate_all_pbs
    a = make_workout(id=1, distance_meters=2000, time_seconds=450)
    b = make_workout(id=2, distance_meters=2000, time_seconds=450)
    a.raw_json = {"time": 4504}
    b.raw_json = {"time": 4496}
    db.session.commit()
    recalculate_all_pbs()
    pb = PersonalBest.query.filter_by(category="2000m").one()
    assert pb.workout_id == 2
    assert pb.value_formatted == "7:29.6"


def test_time_piece_pb_ignores_intervals(app_ctx, make_workout):
    from models import db, PersonalBest
    from pb_engine import recalculate_all_pbs
    make_workout(id=1, distance_meters=7000, time_seconds=1800)
    make_workout(id=2, distance_meters=9000, time_seconds=1800, rest_time_seconds=300)
    recalculate_all_pbs()
    assert PersonalBest.query.filter_by(category="30min").one().value_meters == 7000


def test_2k_legend_badge_ignores_intervals(app_ctx, make_workout):
    from models import db
    from badge_engine import _check_2k_legend
    make_workout(id=1, distance_meters=2000, time_seconds=420, rest_distance_meters=200)
    assert _check_2k_legend()[0] is False
    make_workout(id=2, distance_meters=2000, time_seconds=450)
    assert _check_2k_legend()[0] is True


def test_sync_looks_back_past_the_last_workout_date(app_ctx, make_workout):
    """A workout uploaded late (dated before the last one we hold) must not be missed."""
    from c2_api import C2ApiClient
    make_workout(id=1, workout_date=date.today() - timedelta(days=2))
    client = C2ApiClient("a", "b", "c")
    with patch.object(C2ApiClient, "get_results", return_value=[]) as gr:
        client.sync_workouts()
    since = gr.call_args.kwargs["since_date"]
    assert since <= date.today() - timedelta(days=10)


def test_sync_since_ignores_csv_import_time(app_ctx, make_workout):
    from models import db, Workout
    from datetime import datetime
    from c2_api import C2ApiClient
    w = make_workout(id=1, workout_date=date(2020, 1, 5))
    w.synced_at = datetime.utcnow()   # CSV imported just now
    db.session.commit()
    with patch.object(C2ApiClient, "get_results", return_value=[]) as gr:
        C2ApiClient("a", "b", "c").sync_workouts()
    assert gr.call_args.kwargs["since_date"] < date(2020, 2, 1)


def test_load_master_needs_consecutive_calendar_weeks(app_ctx, make_workout):
    from badge_engine import _check_load_master
    monday = date.today() - timedelta(days=date.today().weekday())
    # Ten weeks, but only every other week has rowing: gaps mean it is not four steady weeks.
    for i in range(10):
        make_workout(id=100 + i, workout_date=monday - timedelta(weeks=2 * i), distance_meters=10000)
    assert _check_load_master()[0] is False


def test_csv_import_rounds_like_the_api():
    from import_csv import parse_pace, classify_row
    assert parse_pace("2:00.9") == 121
    w, _ = classify_row({"Type": "RowErg", "Log ID": "5", "Date": "2024-01-01 07:00:00",
                         "Work Time (Seconds)": "450.9", "Work Distance": "2000"})
    assert w.time_seconds == 451


def test_scheduler_sync_hour_from_env(monkeypatch):
    import importlib, scheduler
    monkeypatch.setenv("SYNC_HOUR", "9")
    monkeypatch.setenv("SYNC_MINUTE", "0")
    importlib.reload(scheduler)
    trig = scheduler._after_sync(30)
    fields = {f.name: str(f) for f in trig.fields}
    assert fields["hour"] == "9" and fields["minute"] == "30"
    monkeypatch.delenv("SYNC_HOUR"); monkeypatch.delenv("SYNC_MINUTE")
    importlib.reload(scheduler)
