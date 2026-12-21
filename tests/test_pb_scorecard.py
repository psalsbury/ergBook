"""PB scorecard by season (replaces the Best Splits table on /pb)."""
from datetime import date

from pb_engine import pb_scorecard, _tenths_from_text, _gap_text


def test_text_helpers():
    assert _tenths_from_text("6:43.3") == 4033 and _tenths_from_text("1:40") == 1000 and _tenths_from_text("x") is None
    assert _gap_text(32) == "+3.2s" and _gap_text(754) == "+1:15.4"


def _two_k(make, id, d, secs):
    make(id=id, workout_date=d, distance_meters=2000, time_seconds=secs)


def test_scorecard_best_per_season_gap_and_pb_season(full_make_workout, full_app_ctx):
    _two_k(full_make_workout, 1, date(2018, 1, 31), 403)     # 6:43 - the PB, season 2017/18
    _two_k(full_make_workout, 2, date(2018, 3, 1), 420)      # slower, same season
    _two_k(full_make_workout, 3, date(2025, 11, 5), 498)     # 8:18, season 2025/26
    sc = pb_scorecard()
    assert sc["seasons"] == ["2017/18", "2025/26"]
    row = next(r for r in sc["rows"] if r["category"] == "2000m")
    first, second = row["cells"]
    assert first["is_pb"] and first["gap"] == "" and row["pb_season"] == "2017/18"
    assert not second["is_pb"] and second["gap"] == "+1:35.0"          # 8:18 vs 6:43
    assert row["stood_text"].endswith("years")


def test_scorecard_time_pieces_use_metres(full_make_workout, full_app_ctx):
    full_make_workout(id=10, workout_date=date(2024, 6, 1), distance_meters=7500, time_seconds=1800)
    full_make_workout(id=11, workout_date=date(2025, 6, 1), distance_meters=7400, time_seconds=1800)
    row = next(r for r in pb_scorecard()["rows"] if r["category"] == "30min")
    assert row["cells"][0]["is_pb"] and row["cells"][0]["value"] == "7,500m"
    assert row["cells"][1]["gap"] == "-100m"


def test_pb_page_shows_scorecard_not_best_splits(client, full_make_workout):
    full_make_workout(id=1, workout_date=date(2018, 1, 31), distance_meters=2000, time_seconds=403)
    body = client.get("/pb").data.decode("utf-8")
    assert "PB scorecard by season" in body and "pbs-table" in body
    assert "Best Splits" not in body


def test_pb_page_empty_scorecard_message(client):
    assert "scorecard will appear here" in client.get("/pb").data.decode("utf-8")


def test_scorecard_shows_every_season_by_default(full_make_workout, full_app_ctx):
    for i in range(12):
        full_make_workout(id=100 + i, workout_date=date(2012 + i, 6, 1), distance_meters=2000, time_seconds=420 + i)
    assert len(pb_scorecard()["seasons"]) == 12
    assert len(pb_scorecard(max_seasons=8)["seasons"]) == 8
