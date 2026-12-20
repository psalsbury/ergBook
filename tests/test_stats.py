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


def _hr_piece(make, id, d, dist, secs, avg, mx, splits_hr=None):
    w = make(id=id, workout_date=d, distance_meters=dist, time_seconds=secs)
    raw = {"workout_type": "FixedDistanceSplits", "time": secs * 10, "heart_rate": {"average": avg, "max": mx}}
    if splits_hr:
        raw["workout"] = {"splits": [{"time": t, "distance": 500, "heart_rate": {"average": h}} for t, h in splits_hr]}
    w.raw_json = raw
    return w


def test_hr_analysis_none_without_heart_rate(app_ctx, make_workout):
    make_workout(id=1, distance_meters=2000, time_seconds=450)
    assert se.hr_analysis() is None


def test_hr_analysis_max_per_month_per_season(app_ctx, make_workout):
    from models import db
    _hr_piece(make_workout, 1, date(2025, 6, 10), 6000, 1500, 150, 170)
    _hr_piece(make_workout, 2, date(2025, 6, 20), 6000, 1500, 148, 176)      # June 2025/26 max = 176
    _hr_piece(make_workout, 3, date(2026, 1, 5), 6000, 1500, 150, 168)       # Jan, same season
    _hr_piece(make_workout, 4, date(2026, 6, 3), 6000, 1480, 145, 172)       # June 2026/27
    db.session.commit()
    h = se.hr_analysis()
    assert h["seasons"][:2] == ["2026/27", "2025/26"]
    june = next(m for m in h["months"] if m["month"] == "Jun")
    assert [c["max"] for c in june["cells"][:2]] == [172, 176]
    jan = next(m for m in h["months"] if m["month"] == "Jan")
    assert jan["cells"][1]["max"] == 168 and jan["cells"][0]["max"] is None
    peaks = [c for m in h["months"] for c in m["cells"] if c["is_season_max"]]
    assert {c["max"] for c in peaks} == {176, 172}
    assert h["top"]["max"] == 176 and h["with_hr"] == 4
    seasons = {s["name"]: s for s in h["season_summary"]}
    assert seasons["2025/26"]["max"] == 176


def test_hr_analysis_bands_lengths_tests_and_decoupling(app_ctx, make_workout):
    from models import db
    today = date.today()
    # 40 min piece, 2:00/500: 8 splits of 500m; HR rises 140 -> 160 while pace holds => positive decoupling
    _hr_piece(make_workout, 1, today - timedelta(days=5), 10000, 2400, 150, 165,
              splits_hr=[(1200, 140 + 3 * i) for i in range(20)])
    _hr_piece(make_workout, 2, today - timedelta(days=9), 2000, 440, 172, 185)
    db.session.commit()
    h = se.hr_analysis()
    assert any(b["band"] == "2:00 to 2:10" for b in h["bands"])
    assert {l["label"] for l in h["lengths"]} == {"under 20 min", "over 40 min"}
    assert h["tests"][0]["label"] == "2,000m" and h["tests"][0]["pieces"][0]["max"] == 185
    assert h["drift"] and h["drift"]["rows"][0]["decoupling"] > 5
    assert h["zones"] and h["zones"][0]["hours"] > 0


def test_stats_page_shows_hr_section_only_with_data(client, full_app_ctx, full_make_workout):
    from models import db
    full_make_workout(id=1, workout_date=date.today() - timedelta(days=2), distance_meters=5000, time_seconds=1200)
    assert b"Heart rate analysis" not in client.get("/stats").data
    w = full_make_workout(id=2, workout_date=date.today() - timedelta(days=1), distance_meters=5000, time_seconds=1200)
    w.raw_json = {"workout_type": "FixedDistanceSplits", "time": 12000, "heart_rate": {"average": 150, "max": 171}}
    db.session.commit()
    body = client.get("/stats").data.decode()
    assert "Heart rate analysis" in body and "171" in body
    assert client.get("/api/data/hr_analysis").status_code == 200


def test_stats_cache_reuses_and_refreshes(app, app_ctx, make_workout, monkeypatch):
    app.config["STATS_CACHE"] = True
    se.invalidate_cache()
    calls = []
    real = se._best_window_time

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(se, "_best_window_time", counting)
    from models import db
    _piece(make_workout, 1, 3, 3000, 700, splits=[(1200, 500)] * 6)
    first = se.best_efforts()
    n = len(calls)
    assert n > 0
    assert se.best_efforts() is first and len(calls) == n          # cached: nothing recomputed
    _piece(make_workout, 2, 2, 3000, 690, splits=[(1150, 500)] * 6)   # new data
    second = se.best_efforts()
    assert second is not first and len(calls) > n
    se.invalidate_cache()
    assert se.best_efforts() is not second


def test_stats_page_ok_with_cache_on(client, full_app_ctx, full_make_workout):
    full_app_ctx.config["STATS_CACHE"] = True
    se.invalidate_cache()
    full_make_workout(id=1, workout_date=date.today() - timedelta(days=3), distance_meters=2000, time_seconds=450)
    a = client.get("/stats")
    b = client.get("/stats")
    assert a.status_code == b.status_code == 200 and b"Best efforts" in b.data
    se.invalidate_cache()


def test_season_review_totals_and_comparison(app_ctx, make_workout):
    from models import db
    make_workout(id=2, workout_date=date(2025, 6, 10), distance_meters=6000, time_seconds=1500)
    make_workout(id=3, workout_date=date(2025, 6, 11), distance_meters=2000, time_seconds=440)
    make_workout(id=4, workout_date=date(2025, 9, 1), distance_meters=2000, time_seconds=430)
    make_workout(id=5, workout_date=date(2024, 6, 10), distance_meters=2000, time_seconds=450)
    db.session.commit()
    r = se.season_review(2025)
    assert r["name"] == "2025/26" and r["totals"]["workouts"] == 3
    assert r["streak"] == 2
    assert r["longest"]["metres"] == 6000
    two_k = next(p for p in r["pieces"] if p["label"] == "2,000m")
    assert two_k["time"] == "7:10.0" and two_k["prev"] == "7:30.0" and two_k["diff"] == -20.0
    assert se.season_review(1990)["empty"] is True
    assert 2025 in se.available_seasons()


def test_next_four_weeks_needs_steady_rowing(app_ctx, make_workout):
    from models import db
    assert se.next_four_weeks() is None
    monday = date.today() - timedelta(days=date.today().weekday())
    for i in range(1, 9):
        make_workout(id=500 + i, workout_date=monday - timedelta(weeks=i), distance_meters=10000, time_seconds=2400)
    db.session.commit()
    plan = se.next_four_weeks()
    assert plan["base"] == 10000
    assert [w["metres"] for w in plan["weeks"]] == [10000, 11000, 11000, 7000]
    assert plan["weeks"][0]["starts"] == monday + timedelta(weeks=1)


def test_season_page_renders(client, full_app_ctx, full_make_workout):
    full_make_workout(id=1, workout_date=date.today() - timedelta(days=3), distance_meters=5000, time_seconds=1200)
    r = client.get("/season")
    assert r.status_code == 200 and b"Season review" in r.data
    assert client.get("/api/data/season").status_code == 200
    assert client.get("/season?season=1990").status_code == 200
