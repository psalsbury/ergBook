"""
Route tests for blueprints/gamification.py — hub, badges, journeys
(Rhine/Holland/Trans-Canada/Route 66), season challenges, versus board.

badge_engine.py's evaluation rules already have their own dedicated test
file; these confirm the routes render, journeys can be started/restarted,
and the JSON APIs return the expected shape.
"""

import pytest

from models import Journey
from blueprints.gamification import _layout_geo_route
from journeys_data import JOURNEYS, JOURNEYS_BY_KEY


# --------------------------------------------------------------------------- #
#  _layout_geo_route() — marker interpolation for the real Leaflet maps       #
# --------------------------------------------------------------------------- #

def test_layout_geo_route_marker_at_first_waypoint_when_pct_zero():
    waypoints = [{"lat": 10.0, "lon": 20.0}, {"lat": 12.0, "lon": 24.0}, {"lat": 14.0, "lon": 28.0}]
    out, marker = _layout_geo_route(waypoints, pct=0)
    assert out is waypoints
    assert marker == {"lat": 10.0, "lon": 20.0}


def test_layout_geo_route_marker_at_last_waypoint_when_pct_100():
    waypoints = [{"lat": 10.0, "lon": 20.0}, {"lat": 12.0, "lon": 24.0}, {"lat": 14.0, "lon": 28.0}]
    _, marker = _layout_geo_route(waypoints, pct=100)
    assert marker == {"lat": 14.0, "lon": 28.0}


def test_layout_geo_route_marker_interpolates_between_flanking_waypoints():
    # 3 waypoints -> 2 index-segments; 50% overall progress lands exactly on
    # the middle waypoint (same index-based interpolation the old SVG used).
    waypoints = [{"lat": 0.0, "lon": 0.0}, {"lat": 10.0, "lon": 10.0}, {"lat": 20.0, "lon": 20.0}]
    _, marker = _layout_geo_route(waypoints, pct=50)
    assert marker == {"lat": 10.0, "lon": 10.0}

    _, marker = _layout_geo_route(waypoints, pct=25)
    assert marker["lat"] == 5.0
    assert marker["lon"] == 5.0


@pytest.mark.parametrize("journey", JOURNEYS, ids=[j["key"] for j in JOURNEYS])
def test_every_journey_is_well_formed(journey):
    wps = journey["waypoints"]
    assert journey["waypoints"][0]["km"] == 0
    assert wps[-1]["km"] == journey["total_km"]
    assert journey["total_m"] == round(journey["total_km"] * 1000)
    kms = [w["km"] for w in wps]
    assert kms == sorted(kms)
    if journey["map"]:
        for wp in wps:
            assert -90 <= wp["lat"] <= 90
            assert -180 <= wp["lon"] <= 360          # the equator keeps heading east past 180
    else:
        assert all("lat" not in wp for wp in wps)


def test_journeys_run_from_short_to_epic():
    kms = [j["total_km"] for j in JOURNEYS]
    assert kms == sorted(kms)
    # plenty of quick wins under a million metres, and the big ones too
    assert sum(1 for k in kms if k < 1000) >= 6
    assert {"channel", "atlantic", "globe", "moon"} <= set(JOURNEYS_BY_KEY)
    assert JOURNEYS_BY_KEY["globe"]["total_km"] == 40075 and JOURNEYS_BY_KEY["moon"]["total_km"] == 384400


# --------------------------------------------------------------------------- #
#  Hub / badges                                                               #
# --------------------------------------------------------------------------- #

def test_hub_page_empty(client):
    resp = client.get("/gamification/")
    assert resp.status_code == 200


def test_hub_page_with_data(client, full_make_workout):
    full_make_workout(id=1, distance_meters=2000, time_seconds=480)
    resp = client.get("/gamification/")
    assert resp.status_code == 200


def test_badges_page(client):
    resp = client.get("/gamification/badges")
    assert resp.status_code == 200


def test_api_badges_check(client):
    resp = client.post("/gamification/api/badges/check")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"
    assert isinstance(data["newly_awarded"], list)


def test_api_badges_check_emails_newly_awarded(client, full_make_workout, sent_messages):
    """A workout crossing the 2k-legend threshold should both award the
    badge and send exactly one notification email for it."""
    full_make_workout(id=1, distance_meters=2000, time_seconds=480)

    resp = client.post("/gamification/api/badges/check")
    data = resp.get_json()
    assert "2k_legend" in data["newly_awarded"]

    assert len(sent_messages) == 1
    assert "badge" in sent_messages[0].subject.lower()


def test_api_badges_check_no_email_when_nothing_new(client, sent_messages):
    resp = client.post("/gamification/api/badges/check")
    assert resp.get_json()["newly_awarded"] == []
    assert sent_messages == []


def test_api_badges_list(client):
    resp = client.get("/gamification/api/badges")
    assert resp.status_code == 200
    data = resp.get_json()
    assert isinstance(data, list)
    assert len(data) > 0  # seed_badges() runs at app creation
    assert "badge_key" in data[0]


# --------------------------------------------------------------------------- #
#  Journeys — page loads with no active journey                               #
# --------------------------------------------------------------------------- #

def test_journeys_hub_page(client):
    resp = client.get("/gamification/journeys")
    assert resp.status_code == 200


def test_journey_pages_with_no_active_journey(client):
    for j in JOURNEYS:
        resp = client.get(f"/gamification/journey/{j['key']}")
        assert resp.status_code == 200, j["key"]
        from markupsafe import escape
        assert str(escape(j["name"])) in resp.data.decode("utf-8")
    assert client.get("/gamification/journey/nonsense").status_code == 404


def test_journeys_page_groups_short_and_epic(client):
    body = client.get("/gamification/journeys").data.decode("utf-8")
    assert "Quick wins" in body and "Epic journeys" in body
    assert "jscene--sea" in body and "jscene--space" in body
    assert "To the Moon" in body and "The Boat Race" in body


# --------------------------------------------------------------------------- #
#  Journeys — start / restart                                                 #
# --------------------------------------------------------------------------- #

def test_journey_start_creates_active_journey(client, full_app_ctx):
    resp = client.post("/gamification/journey/boatrace/start")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/gamification/journey/boatrace")

    journeys = Journey.query.filter_by(route_key="boatrace").all()
    assert len(journeys) == 1
    assert journeys[0].completed is False


def test_journey_restart_completes_previous_and_starts_new(client, full_app_ctx):
    client.post("/gamification/journey/boatrace/start")
    client.post("/gamification/journey/boatrace/start")  # restart

    journeys = Journey.query.filter_by(route_key="boatrace").order_by(Journey.id).all()
    assert len(journeys) == 2
    assert journeys[0].completed is True   # old one force-completed
    assert journeys[1].completed is False  # new active one


def test_journey_start_any_and_unknown(client, full_app_ctx):
    for j in JOURNEYS:
        assert client.post(f"/gamification/journey/{j['key']}/start").status_code == 302
    assert Journey.query.count() == len(JOURNEYS)
    assert client.post("/gamification/journey/nonsense/start").status_code == 404


def test_journey_page_reflects_active_journey(client, full_make_workout):
    client.post("/gamification/journey/windermere/start")
    full_make_workout(id=1, distance_meters=10_000, time_seconds=2400)
    body = client.get("/gamification/journey/windermere").data.decode("utf-8")
    assert "55.56%" in body or "55.5" in body            # 10 km of 18 km
    assert "jscene-vehicle" in body and "journeyMap" in body


def test_moon_journey_has_no_map(client, full_make_workout):
    client.post("/gamification/journey/moon/start")
    full_make_workout(id=1, distance_meters=10_000, time_seconds=2400)
    body = client.get("/gamification/journey/moon").data.decode("utf-8")
    assert "jscene--space" in body and "journeyMap" not in body


def test_hub_shows_active_journeys(client, full_make_workout):
    client.post("/gamification/journey/marathon/start")
    body = client.get("/gamification/").data.decode("utf-8")
    assert "The Marathon" in body and "jscene" in body


# --------------------------------------------------------------------------- #
#  Season challenges / versus                                                 #
# --------------------------------------------------------------------------- #

def test_challenges_page(client):
    resp = client.get("/gamification/challenges")
    assert resp.status_code == 200


def test_challenge_history_quarter_bounds_never_overlap():
    from blueprints.gamification import _quarter_bounds
    seen_days = set()
    for i in range(0, 8):
        start, end, _ = _quarter_bounds(i)
        assert start <= end
        days = (end - start).days + 1
        assert days in (90, 91, 92)   # a real calendar quarter, nothing wider
        assert not (start in seen_days or end in seen_days)
        seen_days.add(start)
        seen_days.add(end)


def test_challenge_history_reports_past_quarter_hit(client, full_app_ctx, full_make_workout):
    from datetime import date
    from blueprints.gamification import challenge_history, _quarter_bounds

    last_q_start, last_q_end, _ = _quarter_bounds(1)
    full_make_workout(id=1, distance_meters=200_000, time_seconds=48_000,
                       workout_date=last_q_start + (last_q_end - last_q_start) // 2)

    history = challenge_history(n_quarters=2, n_months=1)
    assert history["quarters"][0]["metres"] == 200_000
    assert history["quarters"][0]["hit"] is True


def test_challenge_history_page_renders_past_periods(client, full_app_ctx):
    resp = client.get("/gamification/challenges")
    assert resp.status_code == 200
    assert b"Challenge History" in resp.data
    assert b"Quarterly Distance" in resp.data
    assert b"Monthly Volume" in resp.data


# --------------------------------------------------------------------------- #
#  Custom goals                                                               #
# --------------------------------------------------------------------------- #

def test_goals_page_empty(client):
    resp = client.get("/gamification/goals")
    assert resp.status_code == 200
    assert b"No goals yet" in resp.data


def test_goals_page_creates_distance_goal(client, full_app_ctx):
    from models import CustomGoal
    resp = client.post("/gamification/goals", data={
        "label": "Row 1,000,000m this year",
        "goal_type": "distance",
        "target_metres": "1000000",
        "deadline": "",
    }, follow_redirects=True)
    assert resp.status_code == 200
    goal = CustomGoal.query.filter_by(label="Row 1,000,000m this year").first()
    assert goal is not None
    assert goal.goal_type == "distance"
    assert goal.target_value == 1_000_000


def test_goals_page_creates_pb_pace_goal(client, full_app_ctx):
    from models import CustomGoal
    resp = client.post("/gamification/goals", data={
        "label": "Break 7:00 for 2k",
        "goal_type": "pb_pace",
        "pb_category": "2000m",
        "target_time": "7:00",
        "deadline": "2026-12-31",
    }, follow_redirects=True)
    assert resp.status_code == 200
    goal = CustomGoal.query.filter_by(label="Break 7:00 for 2k").first()
    assert goal is not None
    assert goal.pb_category == "2000m"
    assert goal.target_value == 420
    assert goal.deadline.isoformat() == "2026-12-31"


def test_goals_page_ignores_incomplete_submission(client, full_app_ctx):
    from models import CustomGoal
    client.post("/gamification/goals", data={"label": "", "goal_type": "distance", "target_metres": ""})
    assert CustomGoal.query.count() == 0


def test_archive_goal(client, full_app_ctx):
    from models import db, CustomGoal
    from goals_engine import create_goal
    goal = create_goal("distance", "Test", 1000)

    resp = client.post(f"/gamification/goals/{goal.id}/archive", follow_redirects=True)
    assert resp.status_code == 200
    assert db.session.get(CustomGoal, goal.id).archived is True


def test_delete_goal(client, full_app_ctx):
    from models import db, CustomGoal
    from goals_engine import create_goal
    goal = create_goal("distance", "Test", 1000)

    resp = client.post(f"/gamification/goals/{goal.id}/delete", follow_redirects=True)
    assert resp.status_code == 200
    assert db.session.get(CustomGoal, goal.id) is None


def test_hub_page_shows_goals_summary(client, full_app_ctx):
    from goals_engine import create_goal
    create_goal("distance", "Row 500,000m", 500_000)
    resp = client.get("/gamification/")
    assert resp.status_code == 200
    assert b"Row 500,000m" in resp.data


def test_versus_page(client):
    resp = client.get("/gamification/versus")
    assert resp.status_code == 200


def test_months_ago_start_lands_on_correct_calendar_month():
    """
    Regression test: the old implementation derived "3 months ago" via a
    fixed timedelta(days=89), which actually spanned a 3-month range rather
    than the single calendar month 3 months prior, and derived "12 months
    ago" by chaining off that already-wrong value instead of counting back
    from today — landing ~4-5 months back instead of 12.
    """
    from datetime import date
    from blueprints.gamification import _months_ago_start

    today = date(2026, 9, 9)
    assert _months_ago_start(today, 1)  == date(2026, 8, 1)
    assert _months_ago_start(today, 3)  == date(2026, 6, 1)
    assert _months_ago_start(today, 12) == date(2025, 9, 1)

    # Year-boundary case
    jan = date(2026, 1, 15)
    assert _months_ago_start(jan, 1)  == date(2025, 12, 1)
    assert _months_ago_start(jan, 12) == date(2025, 1, 1)


def test_versus_data_three_months_ago_is_exactly_one_month_wide(monkeypatch, client, full_app_ctx, full_make_workout):
    """
    The old bug summed a 3-month range (May-July) into the "3 months ago"
    column when today was in September, instead of just June — this pins
    a workout in the month that range incorrectly used to include.
    """
    import blueprints.gamification as gam
    from datetime import date

    class FixedDate(date):
        @classmethod
        def today(cls):
            return date(2026, 9, 9)

    monkeypatch.setattr(gam, "date", FixedDate)

    # Real "3 months ago" (June 2026) — must be included.
    full_make_workout(id=1, distance_meters=1000, time_seconds=240, workout_date=date(2026, 6, 15))
    # Previously wrongly swept into the same column (May 2026) — must not be.
    full_make_workout(id=2, distance_meters=5000, time_seconds=1200, workout_date=date(2026, 5, 15))

    data = gam._get_versus_data()
    three_mo_cell = data["rows"][0]["cells"]["three_months_ago"]
    assert three_mo_cell["raw"] == 1000


def test_versus_delta_marks_a_bigger_past_total_as_better_not_worse(monkeypatch, client, full_app_ctx, full_make_workout):
    """
    Regression: delta used to be computed as this_month minus the past
    column instead of the other way around, inverting every label — a full
    past month with far more metres than the still-in-progress current
    month was marked "worse than this month" even though the legend (and
    common sense, for a higher-is-better metric) says a bigger total should
    be "better".
    """
    import blueprints.gamification as gam
    from datetime import date

    class FixedDate(date):
        @classmethod
        def today(cls):
            return date(2026, 9, 9)

    monkeypatch.setattr(gam, "date", FixedDate)

    # Current month (partial, small total).
    full_make_workout(id=1, distance_meters=1000, time_seconds=240, workout_date=date(2026, 9, 5))
    # Last month (complete, much bigger total) — must read as "better".
    full_make_workout(id=2, distance_meters=10000, time_seconds=2400, workout_date=date(2026, 8, 15))

    data = gam._get_versus_data()
    total_metres_row = next(r for r in data["rows"] if r["metric"] == "total_metres")
    assert total_metres_row["cells"]["last_month"]["delta"] == "better"


def test_api_challenges(client):
    resp = client.get("/gamification/api/challenges")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "quarter" in data
    assert "pb_season" in data


def test_quarterly_challenge_clamps_remaining_and_daily_needed_when_target_exceeded(client, full_app_ctx, full_make_workout):
    """
    Regression: exceeding the quarterly/monthly target used to render
    negative "m to go" and "daily needed" figures instead of a clamped,
    celebratory overshoot state.
    """
    import blueprints.gamification as gam
    from datetime import date

    today = date.today()
    full_make_workout(id=1, distance_meters=250_000, time_seconds=60_000, workout_date=today)

    data = gam._get_challenges()
    assert data["quarter"]["achieved"] > data["quarter"]["target"]
    assert data["quarter"]["exceeded"] is True
    assert data["quarter"]["remaining"] == 0
    assert data["quarter"]["daily_needed"] >= 0
    assert data["quarter"]["overshoot_multiple"] > 1

    assert data["volume_month"]["exceeded"] is True
    assert data["volume_month"]["remaining"] == 0
    assert data["volume_month"]["overshoot_multiple"] > 1


def test_api_versus(client):
    resp = client.get("/gamification/api/versus")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "rows" in data
    assert "col_order" in data


# --------------------------------------------------------------------------- #
#  Journey JSON APIs                                                          #
# --------------------------------------------------------------------------- #

def test_api_journey_no_active_journey(client):
    resp = client.get("/gamification/api/journey/boatrace")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["active"] is False
    assert data["position_km"] == 0
    assert client.get("/gamification/api/journey/nonsense").status_code == 404


def test_api_journey_active_journey_position(client, full_make_workout):
    client.post("/gamification/journey/boatrace/start")
    full_make_workout(id=1, distance_meters=3_400, time_seconds=900)  # half of the 6.8 km course

    data = client.get("/gamification/api/journey/boatrace").get_json()
    assert data["active"] is True
    assert data["journey_metres"] == 3_400
    assert data["pct"] == 50.0
    assert data["marker"] is not None


def test_api_journeys_lists_everything(client):
    data = client.get("/gamification/api/journeys").get_json()
    assert [j["key"] for j in data] == [j["key"] for j in JOURNEYS]
    assert all(j["url"].startswith("/gamification/journey/") for j in data)


# --------------------------------------------------------------------------- #
#  Lifetime ladder: all metres rowed vs every journey                          #
# --------------------------------------------------------------------------- #

def test_ladder_with_no_workouts(client, full_app_ctx):
    from blueprints.gamification import lifetime_ladder
    lad = lifetime_ladder()
    assert lad["total_m"] == 0 and lad["done_count"] == 0 and lad["biggest"] is None
    assert lad["next"]["key"] == "boatrace"


def test_ladder_laps_and_next(client, full_make_workout, full_app_ctx):
    from blueprints.gamification import lifetime_ladder
    full_make_workout(id=1, distance_meters=20_000, time_seconds=5000)   # 20 km
    lad = lifetime_ladder()
    rows = {r["key"]: r for r in lad["rows"]}
    assert rows["boatrace"]["laps"] == 2 and rows["boatrace"]["done"]      # 6.8 km x 2 = 13.6
    assert rows["windermere"]["laps"] == 1
    assert not rows["channel"]["done"] and rows["channel"]["pct"] == round(20 / 34 * 100, 1)
    assert lad["done_count"] == 2 and lad["biggest"]["key"] == "windermere"
    assert lad["next"]["key"] == "channel"


def test_ladder_includes_lifetime_offset_and_renders(client, full_make_workout):
    from models import set_lifetime_total
    full_make_workout(id=1, distance_meters=2_000, time_seconds=480)
    set_lifetime_total(50_000)
    body = client.get("/gamification/journeys").data.decode("utf-8")
    assert "Your rowing so far" in body and "50,000 m" in body
    assert "Covered" in body or "over" in body


# --------------------------------------------------------------------------- #
#  Journeys count only workouts begun after Start was pressed                  #
# --------------------------------------------------------------------------- #

def test_row_done_before_pressing_start_does_not_count(client, full_make_workout, full_app_ctx):
    from datetime import datetime, timedelta
    full_make_workout(id=1, distance_meters=10_000, time_seconds=2400,
                      started_at=datetime.now() - timedelta(hours=2))      # rowed earlier today
    client.post("/gamification/journey/boatrace/start")
    data = client.get("/gamification/api/journey/boatrace").get_json()
    assert data["journey_metres"] == 0 and data["active"] is True and data["complete"] is False


def test_row_after_pressing_start_counts(client, full_make_workout, full_app_ctx):
    from datetime import datetime, timedelta
    client.post("/gamification/journey/boatrace/start")
    full_make_workout(id=2, distance_meters=3_000, time_seconds=700,
                      started_at=datetime.now() + timedelta(minutes=5))
    assert client.get("/gamification/api/journey/boatrace").get_json()["journey_metres"] == 3_000


def test_earlier_day_never_counts_and_later_day_does(client, full_make_workout, full_app_ctx):
    from datetime import date, datetime, timedelta
    client.post("/gamification/journey/boatrace/start")
    full_make_workout(id=3, workout_date=date.today() - timedelta(days=1), distance_meters=5_000, time_seconds=1200)
    assert client.get("/gamification/api/journey/boatrace").get_json()["journey_metres"] == 0
    full_make_workout(id=4, workout_date=date.today() + timedelta(days=1), distance_meters=1_000, time_seconds=240)
    assert client.get("/gamification/api/journey/boatrace").get_json()["journey_metres"] == 1_000


def test_legacy_journey_without_start_time_counts_whole_start_day(client, full_make_workout, full_app_ctx):
    from datetime import date, datetime, timedelta
    from models import db, Journey
    db.session.add(Journey(route_key="boatrace", start_date=date.today(), completed=False))
    db.session.commit()
    full_make_workout(id=5, distance_meters=2_000, time_seconds=480,
                      started_at=datetime.now() - timedelta(hours=3))
    assert client.get("/gamification/api/journey/boatrace").get_json()["journey_metres"] == 2_000


def test_started_at_parsed_from_c2_date_and_backfilled(full_app_ctx):
    from datetime import datetime
    from c2_api import parse_started_at, _map_result_to_workout
    assert parse_started_at("2026-12-21 08:15:30") == datetime(2026, 12, 21, 8, 15, 30)
    assert parse_started_at("2026-12-21") is None and parse_started_at(None) is None
    w = _map_result_to_workout({"id": 99, "date": "2026-12-21 08:15:30", "distance": 1000, "time": 3000})
    assert w.started_at == datetime(2026, 12, 21, 8, 15, 30)
    from models import db, Workout
    from app import _backfill_started_at
    w.started_at = None
    db.session.add(w); db.session.commit()
    _backfill_started_at()
    assert db.session.get(Workout, 99).started_at == datetime(2026, 12, 21, 8, 15, 30)


# --------------------------------------------------------------------------- #
#  Re-sync from a date keeps the lifetime total                                #
# --------------------------------------------------------------------------- #

def test_resync_since_adds_missing_and_keeps_lifetime_total(client, full_make_workout, monkeypatch):
    from models import lifetime_total, set_lifetime_total
    import c2_api
    full_make_workout(id=1, distance_meters=5_000, time_seconds=1200)
    set_lifetime_total(100_000)
    seen = {}

    def fake_sync(self, app=None, since=None):
        seen["since"] = since
        full_make_workout(id=2, distance_meters=7_000, time_seconds=1700)   # a workout we were missing
        return {"inserted": 1, "skipped": 1, "errors": 0, "message": "Sync complete. 1 new workouts added."}

    monkeypatch.setattr(c2_api.C2ApiClient, "sync_workouts", fake_sync)
    monkeypatch.setattr(c2_api.C2ApiClient, "is_configured", lambda self: True)
    resp = client.post("/sync?since=2016-01-01")
    assert resp.status_code == 200
    from datetime import date
    assert seen["since"] == date(2016, 1, 1)
    assert lifetime_total() == 100_000
    assert "Lifetime total kept" in resp.get_json()["message"]


def test_resync_rejects_bad_date_and_settings_has_form(client, monkeypatch):
    import c2_api
    monkeypatch.setattr(c2_api.C2ApiClient, "is_configured", lambda self: True)
    assert client.post("/sync?since=nonsense").status_code == 400
    body = client.get("/settings").data.decode("utf-8")
    assert "Re-sync workouts" in body and "2016-01-01" in body


def test_sync_keeps_pages_fetched_before_a_failure(full_app_ctx, monkeypatch):
    import c2_api
    from models import Workout
    client = c2_api.C2ApiClient.__new__(c2_api.C2ApiClient)
    client.access_token = "x"; client.refresh_token = "x"; client.last_error = None
    monkeypatch.setattr(c2_api.C2ApiClient, "is_configured", lambda self: True)
    monkeypatch.setattr(c2_api, "other_machines", lambda: [])

    def fake_results(self, since_date=None, machine="rower"):
        self.last_error = "C2 API request failed: timed out"
        return [{"id": 501, "date": "2020-01-02 07:00:00", "distance": 2000, "time": 4800}]

    monkeypatch.setattr(c2_api.C2ApiClient, "get_results", fake_results)
    out = client.sync_workouts()
    assert out["inserted"] == 1 and out["errors"] >= 1 and "Stopped early" in out["message"]
    assert Workout.query.get(501) is not None


def test_best_effort_splits_must_add_up_to_the_workout(full_app_ctx):
    from datetime import date
    from models import db, Workout
    from stats_engine import _points_for, _splits_match_piece
    bad = Workout(id=801, workout_date=date(2022, 8, 8), workout_type="rower", distance_meters=57, time_seconds=96,
                  raw_json={"workout": {"splits": [{"time": 955, "distance": 22119}]}})
    good = Workout(id=802, workout_date=date(2022, 8, 9), workout_type="rower", distance_meters=2000, time_seconds=480,
                   raw_json={"workout": {"splits": [{"time": 1200, "distance": 500}] * 4}})
    db.session.add_all([bad, good]); db.session.commit()
    assert _points_for(bad) == (None, None)
    pts, source = _points_for(good)
    assert source == "splits" and pts[-1] == (4800, 2000)


def test_resync_refreshes_a_workout_corrected_on_concept2(full_app_ctx, monkeypatch):
    from datetime import date
    import c2_api
    from models import db, Workout
    old = {"id": 601, "date": "2016-02-12 07:00:00", "distance": 500, "time": 11986, "type": "rower"}
    new = {"id": 601, "date": "2016-02-12 07:00:00", "distance": 5000, "time": 11986, "type": "rower"}
    db.session.add(Workout(id=601, workout_date=date(2016, 2, 12), workout_type="rower", distance_meters=500,
                           time_seconds=1198, raw_json=old, notes="keep me"))
    csv_row = Workout(id=602, workout_date=date(2016, 2, 13), workout_type="rower", distance_meters=2000, time_seconds=420, raw_json=None)
    db.session.add(csv_row); db.session.commit()

    client = c2_api.C2ApiClient.__new__(c2_api.C2ApiClient)
    client.access_token = "x"; client.refresh_token = "x"; client.last_error = None
    monkeypatch.setattr(c2_api.C2ApiClient, "is_configured", lambda self: True)
    monkeypatch.setattr(c2_api, "other_machines", lambda: [])
    csv_api = {"id": 602, "date": "2016-02-13 07:00:00", "distance": 9999, "time": 4200, "type": "rower"}
    monkeypatch.setattr(c2_api.C2ApiClient, "get_results", lambda self, since_date=None, machine="rower": [new, csv_api])

    out = client.sync_workouts()                       # normal sync: nothing is refreshed
    assert out["inserted"] == 0 and out.get("updated", 0) == 0 and db.session.get(Workout, 601).distance_meters == 500
    out = client.sync_workouts(since=date(2016, 1, 1))  # explicit re-sync refreshes the corrected row
    w = db.session.get(Workout, 601)
    assert out["updated"] == 1 and w.distance_meters == 5000 and w.notes == "keep me"
    assert db.session.get(Workout, 602).distance_meters == 2000   # CSV rows are never overwritten
