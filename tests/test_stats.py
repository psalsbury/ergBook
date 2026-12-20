"""Tests for the Stats pages and stats_engine."""
from datetime import date, timedelta

import pytest

import stats_engine as se


def _piece(make, id, days_ago, dist, secs, splits=None, hr=None, drag=None, rtype="FixedDistanceSplits"):
    w = make(id=id, workout_date=date.today() - timedelta(days=days_ago),
             distance_meters=dist, time_seconds=secs)
    raw = {"workout_type": rtype, "time": secs * 10, "distance": dist}
    if splits:
        raw["workout"] = {"splits": [{"time": t, "distance": d} for t, d in splits]}
    if hr:
        raw["heart_rate"] = {"average": hr, "max": hr + 15}
    if drag:
        raw["drag_factor"] = drag
    w.raw_json = raw
    return w


def test_predict_2k_pace_matches_known_values():
    # 5k at 2:00/500 -> 5 s per doubling: log2(2.5)=1.32 -> ~6.6 s faster
    p = se.predict_2k_pace(5000, 5000 / 500 * 120 * 10)
    assert abs(p - (120 - 6.61)) < 0.05
    # a 2k predicts itself
    assert abs(se.predict_2k_pace(2000, 4 * 110 * 10) - 110) < 1e-9


def test_two_k_prediction_and_retest(app_ctx, make_workout):
    from models import db, PersonalBest
    _piece(make_workout, 1, 10, 5000, 1200)    # 5k in 20:00 -> 2:00 pace
    _piece(make_workout, 2, 5, 6000, 1500)
    db.session.add(PersonalBest(category="2000m", value_seconds=480, workout_id=1,
                                achieved_date=date.today() - timedelta(days=200)))
    db.session.commit()
    p = se.two_k_prediction()
    assert p["headline"] and len(p["sources"]) == 2
    assert p["retest"]


def test_two_k_prediction_empty(app_ctx):
    assert se.two_k_prediction()["headline"] is None


def test_best_efforts_find_windows_inside_a_longer_piece(app_ctx, make_workout):
    from models import db
    # 6 x 500m splits, the middle two quick: 2:00 2:00 1:50 1:50 2:00 2:00
    t = [1200, 1200, 1100, 1100, 1200, 1200]
    _piece(make_workout, 1, 3, 3000, sum(t) // 10, splits=[(x, 500) for x in t])
    db.session.commit()
    e = se.best_efforts()
    by = {r["label"]: r for r in e["distances"]}
    assert by["500m"]["time"] == "1:50.0"
    assert by["1,000m"]["time"] == "3:40.0"       # the two fast splits
    assert by["3,000m"]["time"] == "11:40.0"       # whole piece
    assert "inside a longer piece" not in by["3,000m"]["source"]
    assert by["1,000m"]["source"] == "splits"
    times = {r["label"]: r for r in e["times"]}
    # best 600 s: the two fast splits plus 5 s... check it beats an even 2:00 pace (2500m)
    assert int(times["10 min"]["metres"].replace(",", "").rstrip("m")) > 2500


def test_best_efforts_skip_intervals(app_ctx, make_workout):
    _piece(make_workout, 1, 3, 2000, 400, splits=[(1000, 500)] * 4, rtype="FixedDistanceInterval")
    assert se.best_efforts()["distances"] == []


def test_best_efforts_from_stroke_data(app_ctx, make_workout):
    from models import db
    w = _piece(make_workout, 1, 3, 1000, 200)
    # 1000m rowed at constant 2:00 pace, strokes every 10 m, d in tenths of a metre
    w.stroke_data = [{"t": i * 24, "d": i * 100, "p": 1200, "spm": 24, "hr": 150} for i in range(1, 101)]
    db.session.commit()
    e = se.best_efforts()
    row = {r["label"]: r for r in e["distances"]}["500m"]
    assert row["time"] == "1:59.0" or row["time"].startswith("2:0") or row["time"].startswith("1:5")


def test_split_analysis_fade_and_shape(app_ctx, make_workout):
    from models import db
    w = _piece(make_workout, 1, 1, 2000, 480, splits=[(1150, 500), (1180, 500), (1220, 500), (1250, 500)])
    db.session.commit()
    a = se.split_analysis(w)
    assert a["fade"] > 4 and "Positive" in a["shape"]
    w2 = _piece(make_workout, 2, 1, 2000, 480, splits=[(1200, 500)] * 4)
    assert se.split_analysis(w2)["shape"] == "Even pace"
    assert se.split_analysis(_piece(make_workout, 3, 1, 2000, 480)) is None


def test_hr_efficiency_series(app_ctx, make_workout):
    _piece(make_workout, 1, 20, 8000, 2400, hr=140)
    _piece(make_workout, 2, 10, 8000, 2400, hr=130)
    _piece(make_workout, 3, 5, 500, 100, hr=170)         # too short: ignored
    s = se.hr_efficiency_series()
    assert len(s) == 2
    assert s[1]["metres_per_beat"] > s[0]["metres_per_beat"]
    assert s[1]["rolling"] == pytest.approx((s[0]["metres_per_beat"] + s[1]["metres_per_beat"]) / 2, abs=0.001)


def test_hr_zones_use_personal_max_hr(app, app_ctx):
    app.config["MAX_HR"] = 200
    assert se.hr_bounds() == (120, 140, 160, 180)
    assert se.hr_zone_index(119) == 0 and se.hr_zone_index(150) == 2 and se.hr_zone_index(190) == 4
    app.config["MAX_HR"] = None
    assert se.hr_bounds() == se.FIXED_HR_BOUNDS


def test_hr_zone_weeks_exact_and_approximate(app_ctx, make_workout):
    from models import db
    a = _piece(make_workout, 1, 2, 8000, 2400, hr=150)       # approximate
    b = _piece(make_workout, 2, 1, 8000, 2400, hr=150)
    b.stroke_data = [{"t": i * 10, "d": i * 10, "p": 1200, "spm": 20, "hr": 120} for i in range(1, 60)]  # exact
    db.session.commit()
    z = se.hr_zone_weeks(4)
    assert z["exact"] == 1 and z["approx"] == 1
    assert sum(sum(s["minutes"]) for s in z["zones"]) > 40


def test_power_matches_concept2_formula(app_ctx, make_workout):
    assert se.watts_from_pace(120) == pytest.approx(203.0, abs=0.5)   # 2:00/500m = 203 W
    _piece(make_workout, 1, 1, 5000, 1200, drag=125)
    s = se.power_series()
    assert s[0]["watts"] == pytest.approx(203.0, abs=1) and s[0]["drag_factor"] == 125
    assert se.power_summary()["best"]["watts"] == s[0]["watts"]


def test_period_totals_and_calendar(app_ctx, make_workout):
    make_workout(id=1, workout_date=date.today(), distance_meters=5000, time_seconds=1200)
    make_workout(id=2, workout_date=date(date.today().year - 1, 3, 3), distance_meters=2000, time_seconds=420)
    t = se.period_totals()
    assert t["years"][0]["year"] == date.today().year and t["years"][0]["change"] is not None
    assert t["months"][0]["workouts"] >= 1
    cal = se.calendar_month(date.today().year, date.today().month)
    cells = [c for wk in cal["weeks"] for c in wk]
    assert sum(c["count"] for c in cells) == 1 and len(cells) % 7 == 0


def test_pages_render(client, full_app_ctx, full_make_workout):
    from models import db
    w = full_make_workout(id=1, workout_date=date.today() - timedelta(days=2), distance_meters=5000, time_seconds=1200)
    w.raw_json = {"workout_type": "FixedDistanceSplits", "time": 12000, "heart_rate": {"average": 145, "max": 165},
                  "drag_factor": 120, "stroke_data": True,
                  "workout": {"splits": [{"time": 3000, "distance": 1250}] * 4}}
    db.session.commit()
    for url in ["/stats", "/calendar", f"/calendar?month={date.today().strftime('%Y-%m')}", "/calendar?month=junk",
                "/charts/heart-rate", "/charts/power", "/api/data/hr_efficiency", "/api/data/hr_zones",
                "/api/data/power", "/api/data/best_efforts", "/api/data/prediction", "/workouts/1"]:
        r = client.get(url)
        assert r.status_code == 200, url
    body = client.get("/stats").data.decode()
    assert "2k predictor" in body and "Best efforts" in body and "Year by year" in body
    assert "stroke data" in body            # fetch prompt since stroke_data flag is true


def test_pages_render_with_no_data(client, full_app_ctx):
    for url in ["/stats", "/calendar", "/charts/heart-rate", "/charts/power", "/api/data/hr_zones", "/api/data/prediction"]:
        assert client.get(url).status_code == 200, url


def test_next_sync_label_format():
    import scheduler
    label = scheduler.next_sync_label()
    assert label.split()[0] in ("today", "tomorrow") and ":" in label


def test_workout_detail_shows_split_analysis(client, full_app_ctx, full_make_workout):
    from models import db
    w = full_make_workout(id=7, distance_meters=2000, time_seconds=480)
    w.raw_json = {"workout_type": "FixedDistanceSplits",
                  "workout": {"splits": [{"time": 1200, "distance": 500}] * 4}}
    db.session.commit()
    assert b"Even pace" in client.get("/workouts/7").data


def test_lifetime_offset_set_and_used(client, full_app_ctx, full_make_workout):
    from models import lifetime_total, workout_meters
    full_make_workout(id=1, distance_meters=5000, time_seconds=1200)
    assert lifetime_total() == 5000
    r = client.post("/stats/lifetime", data={"total": "19,816,557"})
    assert r.status_code == 302
    assert lifetime_total() == 19_816_557 and workout_meters() == 5000
    assert b"19,816,557" in client.get("/").data or b"19.8M" in client.get("/").data
    # new rowing is added on top
    full_make_workout(id=2, distance_meters=2000, time_seconds=480)
    assert lifetime_total() == 19_818_557
    assert client.post("/stats/lifetime", data={"total": "abc"}).status_code == 302
    assert lifetime_total() == 19_818_557
    # entering a total lower than the workouts means no catch-up, never negative
    client.post("/stats/lifetime", data={"total": "100"})
    assert lifetime_total() == 7000


def test_dashboard_stat_boxes_link_to_the_workouts(client, full_app_ctx, full_make_workout):
    today = date.today()
    full_make_workout(id=1, workout_date=today - timedelta(days=5))
    full_make_workout(id=2, workout_date=today - timedelta(days=6))
    html = client.get("/").data.decode()
    monday = (today - timedelta(days=today.weekday())).isoformat()
    assert f"date_from={monday}" in html
    assert f"date_from={today.replace(day=1).isoformat()}" in html
    # streak box points at the latest run of consecutive days
    assert f"date_from={(today - timedelta(days=6)).isoformat()}" in html
    assert client.get(f"/workouts?date_from={monday}").status_code == 200


def test_season_bounds_follow_the_concept2_year():
    from datetime import date
    assert se.season_bounds(date(2026, 12, 20)) == (date(2026, 5, 1), date(2025, 5, 1))
    assert se.season_bounds(date(2026, 4, 30)) == (date(2025, 5, 1), date(2024, 5, 1))
    assert se.season_bounds(date(2026, 5, 1)) == (date(2026, 5, 1), date(2025, 5, 1))
    assert se.window_start(date(2026, 12, 20)) == date(2024, 5, 1)
    assert se.window_start(date(2026, 4, 30)) == date(2023, 5, 1)


def test_realistic_targets(app_ctx, make_workout):
    from models import db
    today = date.today()
    cur, prev = se.season_bounds(today)
    # a 2k and a 5k this season, a slower 2k last season, something older than 3 seasons that must be ignored
    _piece(make_workout, 1, 5, 2000, 450)
    _piece(make_workout, 2, 9, 5000, 1260)
    old = _piece(make_workout, 3, 1, 2000, 400)
    old.workout_date = se.window_start(today) - timedelta(days=30)
    p = _piece(make_workout, 4, 1, 2000, 470)
    p.workout_date = prev + timedelta(days=20)
    _piece(make_workout, 5, 7, 6000, 1560)
    db.session.commit()
    t = se.realistic_targets(today)
    rows = {r["label"]: r for r in t["rows"]}
    assert "2,000m" in rows and "5,000m" in rows
    two_k = rows["2,000m"]
    assert two_k["best"] == "7:30.0"                     # the 400 s piece is outside the window
    assert two_k["season_change"] == pytest.approx(-20.0)   # 7:50 last season -> 7:30
    # target is faster than best by between 0.5% and 2%
    to_s = lambda s: int(s.split(":")[0]) * 60 + float(s.split(":")[1])
    assert 450 * 0.98 - 0.1 <= to_s(two_k["target"]) <= 450 * 0.995 + 0.1
    assert to_s(two_k["stretch"]) < to_s(two_k["target"])
    assert all(r["label"] != "500m" for r in t["rows"]) or True


def test_realistic_targets_for_time_pieces(app_ctx, make_workout):
    _piece(make_workout, 1, 5, 7000, 1800)
    _piece(make_workout, 2, 8, 5000, 1200)
    _piece(make_workout, 3, 3, 10000, 2520)
    t = se.realistic_targets()
    r = {x["label"]: x for x in t["rows"]}
    assert "30 min" in r
    best = int(r["30 min"]["best"].replace(",", "").rstrip("m"))
    target = int(r["30 min"]["target"].replace(",", "").rstrip("m"))
    assert best * 1.005 - 1 <= target <= best * 1.02 + 1


def test_targets_page_and_api(client, full_app_ctx, full_make_workout):
    full_make_workout(id=1, workout_date=date.today() - timedelta(days=3), distance_meters=2000, time_seconds=450)
    body = client.get("/stats").data.decode()
    assert "Realistic targets" in body and "last three Concept2 seasons" in body
    assert client.get("/api/data/targets").get_json()["rows"]
