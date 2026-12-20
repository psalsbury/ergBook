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
    make_workout(id=2, distance_meters=2000, time_seconds=450)
    assert _check_2k_legend()[0] is True


def test_sync_looks_back_past_the_last_workout_date(app_ctx, make_workout, monkeypatch):
    monkeypatch.setenv("SYNC_OTHER_MACHINES", "false")
    """A workout uploaded late (dated before the last one we hold) must not be missed."""
    from c2_api import C2ApiClient
    make_workout(id=1, workout_date=date.today() - timedelta(days=2))
    client = C2ApiClient("a", "b", "c")
    with patch.object(C2ApiClient, "get_results", return_value=[]) as gr:
        client.sync_workouts()
    since = gr.call_args.kwargs["since_date"]
    assert since <= date.today() - timedelta(days=10)


def test_sync_since_ignores_csv_import_time(app_ctx, make_workout, monkeypatch):
    monkeypatch.setenv("SYNC_OTHER_MACHINES", "false")
    from models import db, Workout
    from models import utcnow
    from c2_api import C2ApiClient
    w = make_workout(id=1, workout_date=date(2020, 1, 5))
    w.synced_at = utcnow()   # CSV imported just now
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


def test_pace_badges_need_a_real_piece(app_ctx, make_workout):
    from badge_engine import _check_sub_2_00_pace
    make_workout(id=1, distance_meters=500, time_seconds=110)      # 1:50 pace over 500m: a sprint
    assert _check_sub_2_00_pace()[0] is False
    make_workout(id=2, distance_meters=2000, time_seconds=470)     # 1:57.5 over 2k
    assert _check_sub_2_00_pace()[0] is True


def test_pb_season_counts_attempts_not_just_new_pbs(app_ctx, make_workout):
    from pb_engine import attempted_categories
    make_workout(id=1, workout_date=date.today() - timedelta(days=400), distance_meters=2000, time_seconds=400)   # old, faster
    make_workout(id=2, workout_date=date.today() - timedelta(days=2), distance_meters=2000, time_seconds=450)     # slower: no PB
    make_workout(id=3, workout_date=date.today() - timedelta(days=1), distance_meters=7000, time_seconds=1800)
    got = attempted_categories(date.today() - timedelta(days=30), date.today())
    assert got == {"2000m", "30min"}


def test_challenge_targets_come_from_config(client, full_app_ctx):
    full_app_ctx.config["CHALLENGE_QUARTER_METRES"] = 123_000
    full_app_ctx.config["CHALLENGE_MONTH_METRES"] = 45_000
    from blueprints.gamification import _get_challenges
    c = _get_challenges()
    assert c["quarter"]["target"] == 123_000 and c["volume_month"]["target"] == 45_000


def test_badge_wording_is_refreshed_on_seed(app_ctx):
    from badge_engine import seed_badges
    from models import Badge, db
    seed_badges()
    b = Badge.query.filter_by(badge_key="sub_2_00_pace").one()
    b.badge_desc = "old wording"
    db.session.commit()
    seed_badges()
    assert "2,000m or more" in Badge.query.filter_by(badge_key="sub_2_00_pace").one().badge_desc


def test_sync_stores_skierg_and_bike_apart_from_rowing(app_ctx, make_workout, monkeypatch):
    from c2_api import C2ApiClient
    from models import Workout, lifetime_total
    monkeypatch.setenv("SYNC_OTHER_MACHINES", "skierg,bike")
    base = {"date": "2026-12-01 07:00:00", "time": 6000, "distance": 1500, "workout_type": "FixedDistanceSplits"}

    def fake(self, since_date=None, machine="rower"):
        n = {"rower": 1, "skierg": 2, "bike": 3}[machine]
        return [dict(base, id=900 + n, type=machine, distance=1000 * n)]

    monkeypatch.setattr(C2ApiClient, "get_results", fake)
    out = C2ApiClient("a", "b", "c").sync_workouts()
    assert out["inserted"] == 3 and out["errors"] == 0
    assert {w.id: w.workout_type for w in Workout.query.all()} == {901: "rower", 902: "skierg", 903: "bike"}
    assert lifetime_total() == 6000
    # rowing stats see only the rower piece
    assert Workout.query.filter_by(workout_type="rower").count() == 1


def test_other_machines_can_be_switched_off(monkeypatch):
    from c2_api import other_machines
    monkeypatch.setenv("SYNC_OTHER_MACHINES", "false")
    assert other_machines() == []
    monkeypatch.setenv("SYNC_OTHER_MACHINES", "bike,junk")
    assert other_machines() == ["bike"]


def test_other_machines_never_leak_into_rowing_figures(app_ctx, make_workout):
    """A huge fast BikeErg/SkiErg session must not earn rowing badges or move rowing stats."""
    import badge_engine, stats_engine as se
    from models import db
    make_workout(id=1, distance_meters=2000, time_seconds=600)                    # slow row
    make_workout(id=2, distance_meters=30000, time_seconds=3000, workout_type="bike")
    make_workout(id=3, distance_meters=2000, time_seconds=360, workout_type="skierg")   # 1:30 pace
    db.session.commit()
    assert badge_engine._check_sub_2_00_pace()[0] is False
    assert badge_engine._check_10k_club()[0] is False
    assert badge_engine._check_half_marathon()[0] is False
    pred = se.two_k_prediction()
    assert all(src["distance"] != 30000 for src in (pred or {}).get("sources", []))


def test_backup_is_copied_to_second_folder(tmp_path, monkeypatch):
    import sqlite3
    from flask import Flask
    import backup
    db_file = tmp_path / "data" / "row_tracker.db"
    db_file.parent.mkdir()
    sqlite3.connect(db_file).execute("create table t(x)").connection.close()
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_file}"
    extra = tmp_path / "nas"
    monkeypatch.setenv("BACKUP_COPY_DIR", str(extra))
    backup.backup_database(app)
    assert len(list(extra.glob("row_tracker_*.db"))) == 1
    # a bad second folder must not break the main backup
    monkeypatch.setenv("BACKUP_COPY_DIR", str(db_file))      # a file, not a folder
    backup.backup_database(app)
    assert list((tmp_path / "data" / "backups").glob("row_tracker_*.db"))
