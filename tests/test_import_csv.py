"""
Tests for import_csv.py — CSV row parsing (no DB, no app context required)
and import_rows() — the shared insert logic used by both the CLI script
and the /import web route.
"""

import io

from import_csv import parse_pace, parse_row, classify_row, import_rows
from models import Workout


# ---------------------------------------------------------------------------
# parse_pace
# ---------------------------------------------------------------------------

def test_parse_pace_rounds_subsecond_fraction():
    # Rounded (not floored) so CSV history matches what the API sync stores.
    assert parse_pace("2:28.7") == 2 * 60 + 29
    assert parse_pace("2:28.2") == 2 * 60 + 28


def test_parse_pace_handles_empty_string():
    assert parse_pace("") is None
    assert parse_pace("   ") is None


def test_parse_pace_handles_malformed_string():
    assert parse_pace("not-a-pace") is None


# ---------------------------------------------------------------------------
# parse_row
# ---------------------------------------------------------------------------

def _valid_row(**overrides):
    row = {
        "Type": "RowErg",
        "Log ID": "12345",
        "Date": "2024-11-15 09:32:00",
        "Work Time (Seconds)": "480.0",
        "Work Distance": "2000",
        "Pace": "2:00.0",
        "Stroke Rate/Cadence": "24",
        "Total Cal": "250",
    }
    row.update(overrides)
    return row


def test_parse_row_maps_a_valid_rowerg_row():
    workout = parse_row(_valid_row())
    assert workout is not None
    assert workout.id == 12345
    assert workout.workout_type == "rower"
    assert workout.time_seconds == 480
    assert workout.distance_meters == 2000
    assert workout.avg_pace_seconds == 120
    assert workout.avg_stroke_rate == 24
    assert workout.total_calories == 250
    assert workout.stroke_data is None
    assert workout.raw_json is None


def test_parse_row_skips_non_rowerg_type():
    assert parse_row(_valid_row(Type="BikeErg")) is None


def test_parse_row_skips_missing_log_id():
    assert parse_row(_valid_row(**{"Log ID": ""})) is None


def test_parse_row_skips_non_numeric_log_id():
    assert parse_row(_valid_row(**{"Log ID": "not-a-number"})) is None


def test_parse_row_skips_missing_date():
    assert parse_row(_valid_row(Date="")) is None


def test_parse_row_skips_malformed_date():
    assert parse_row(_valid_row(Date="15/11/2024")) is None


def test_parse_row_tolerates_missing_optional_fields():
    row = _valid_row(**{
        "Work Time (Seconds)": "",
        "Work Distance": "",
        "Pace": "",
        "Stroke Rate/Cadence": "",
        "Total Cal": "",
    })
    workout = parse_row(row)
    assert workout is not None
    assert workout.time_seconds is None
    assert workout.distance_meters is None
    assert workout.avg_pace_seconds is None
    assert workout.avg_stroke_rate is None
    assert workout.total_calories is None


def test_parse_row_ignores_unparseable_numeric_fields_rather_than_crashing():
    row = _valid_row(**{"Work Distance": "N/A", "Total Cal": "N/A"})
    workout = parse_row(row)
    assert workout is not None
    assert workout.distance_meters is None


# ---------------------------------------------------------------------------
# classify_row — same parsing, but distinguishes *why* a row was skipped
# ---------------------------------------------------------------------------

def test_classify_row_valid_row_has_no_skip_reason():
    workout, reason = classify_row(_valid_row())
    assert workout is not None
    assert reason is None


def test_classify_row_non_rowerg_is_expected_filtering():
    workout, reason = classify_row(_valid_row(Type="BikeErg"))
    assert workout is None
    assert reason == "non_rowing"


def test_classify_row_missing_log_id_is_invalid_not_non_rowing():
    workout, reason = classify_row(_valid_row(**{"Log ID": ""}))
    assert workout is None
    assert reason == "invalid"


def test_classify_row_malformed_date_is_invalid_not_non_rowing():
    workout, reason = classify_row(_valid_row(Date="15/11/2024"))
    assert workout is None
    assert reason == "invalid"


def test_classify_row_blank_type_is_invalid_not_non_rowing():
    """A blank Type isn't a deliberate BikeErg/SkiErg entry — it's a
    malformed/blank row and shouldn't hide inside expected filtering."""
    workout, reason = classify_row(_valid_row(Type=""))
    assert workout is None
    assert reason == "invalid"


# ---------------------------------------------------------------------------
# import_rows — shared by the CLI script and the /import web route
# ---------------------------------------------------------------------------

_CSV_HEADER = "Type,Log ID,Date,Work Time (Seconds),Work Distance,Pace,Stroke Rate/Cadence,Total Cal\n"


def _csv_text(*rows: str) -> io.StringIO:
    return io.StringIO(_CSV_HEADER + "\n".join(rows))


def test_import_rows_inserts_valid_and_counts_skips(app_ctx):
    csv_file = _csv_text(
        "RowErg,111,2024-11-15 09:32:00,480.0,2000,2:00.0,24,250",
        "RowErg,112,2024-11-16 09:32:00,240.0,1000,2:00.0,26,120",
        "BikeErg,113,2024-11-17 09:32:00,240.0,1000,2:00.0,26,120",  # non-RowErg
        ",,,,,,,",  # blank/invalid row
    )
    stats = import_rows(csv_file)

    assert stats == {
        "inserted": 2, "skipped": 2,
        "skipped_non_rowing": 1, "skipped_invalid": 1, "skipped_duplicate": 0,
    }
    assert Workout.query.count() == 2
    assert {w.id for w in Workout.query.all()} == {111, 112}


def test_import_rows_skips_ids_already_in_the_database(app_ctx, make_workout):
    make_workout(id=111, distance_meters=2000, time_seconds=480)

    csv_file = _csv_text(
        "RowErg,111,2024-11-15 09:32:00,480.0,2000,2:00.0,24,250",  # already present
        "RowErg,112,2024-11-16 09:32:00,240.0,1000,2:00.0,26,120",  # new
    )
    stats = import_rows(csv_file)

    assert stats == {
        "inserted": 1, "skipped": 1,
        "skipped_non_rowing": 0, "skipped_invalid": 0, "skipped_duplicate": 1,
    }
    assert Workout.query.count() == 2


def test_import_rows_is_idempotent_on_repeat_import(app_ctx):
    row = "RowErg,111,2024-11-15 09:32:00,480.0,2000,2:00.0,24,250"

    first = import_rows(_csv_text(row))
    second = import_rows(_csv_text(row))

    assert first == {
        "inserted": 1, "skipped": 0,
        "skipped_non_rowing": 0, "skipped_invalid": 0, "skipped_duplicate": 0,
    }
    assert second == {
        "inserted": 0, "skipped": 1,
        "skipped_non_rowing": 0, "skipped_invalid": 0, "skipped_duplicate": 1,
    }
    assert Workout.query.count() == 1
