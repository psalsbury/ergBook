"""Setup page: connect to Concept2 from the browser."""
from unittest.mock import patch

from c2_api import C2ApiClient
from models import get_setting, set_setting


def test_dashboard_banner_on_fresh_install_only(client, full_app_ctx, full_make_workout):
    assert b"Connect your Concept2 logbook" in client.get("/").data
    full_make_workout(id=1)
    assert b"Connect your Concept2 logbook" not in client.get("/").data


def test_setup_page_renders(client):
    r = client.get("/setup")
    assert r.status_code == 200 and b"Concept2 token" in r.data


def test_bad_token_is_not_saved(client, full_app_ctx):
    with patch.object(C2ApiClient, "check_connection", return_value=(False, "Concept2 rejected that token.")):
        r = client.post("/setup/connect", data={"token": "nope"}, follow_redirects=True)
    assert b"rejected" in r.data and get_setting("c2_token") is None


def test_good_token_saved_and_used(client, full_app_ctx):
    with patch.object(C2ApiClient, "check_connection", return_value=(True, "Pat Rower")), \
         patch("blueprints.setup._background_sync"):
        r = client.post("/setup/connect", data={"token": "abcdefghijkl"}, follow_redirects=True)
    assert b"Connected to Concept2 as Pat Rower" in r.data
    assert get_setting("c2_token") == "abcdefghijkl"
    c = C2ApiClient.from_app(full_app_ctx)
    assert c.is_configured() and c.refresh_token == "abcdefghijkl"
    page = client.get("/setup").data
    assert b"abcdefghijkl" not in page and b"ijkl" in page          # masked: only the last 4 shown
    client.post("/setup/disconnect")
    assert get_setting("c2_token") is None


def test_env_token_wins(full_app_ctx):
    set_setting("c2_token", "from-db")
    full_app_ctx.config["C2_REFRESH_TOKEN"] = "from-env"
    assert C2ApiClient.from_app(full_app_ctx).refresh_token == "from-env"
    full_app_ctx.config["C2_REFRESH_TOKEN"] = ""


def test_personal_settings_feed_stats(client, full_app_ctx):
    import stats_engine as se
    r = client.post("/setup/personal", data={"max_hr": "188", "weight_kg": "82.5"}, follow_redirects=True)
    assert b"Saved" in r.data
    assert se._cfg("MAX_HR") == 188 and se._cfg("WEIGHT_KG") == 82.5
    bad = client.post("/setup/personal", data={"max_hr": "20"}, follow_redirects=True)
    assert b"between" in bad.data
    client.post("/setup/personal", data={})
    assert se._cfg("MAX_HR") is None


def test_check_connection_handles_failures():
    class R:
        status_code = 401
    with patch("c2_api.requests.get", return_value=R()):
        ok, msg = C2ApiClient("", "", "tok").check_connection()
    assert not ok and "rejected" in msg
    assert C2ApiClient("", "", "").check_connection()[0] is False


def test_secret_key_is_created_once_and_reused(tmp_path, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "row_tracker.db"))
    monkeypatch.setenv("RUN_SCHEDULER", "false")
    from app import create_app
    k1 = create_app().config["SECRET_KEY"]
    k2 = create_app().config["SECRET_KEY"]
    assert k1 == k2 and len(k1) == 64
    assert ((tmp_path / "data" / ".secret_key").stat().st_mode & 0o777) == 0o600


def test_setup_page_age_and_heart_rate_estimate(client, full_app_ctx, full_make_workout):
    from models import db, get_setting
    w = full_make_workout(id=1, distance_meters=2000, time_seconds=480)
    w.heart_rate_max = 174
    db.session.commit()
    client.post("/setup/personal", data={"age": "53", "weight_kg": "83.5"})
    assert get_setting("age") == "53"
    page = client.get("/setup").data.decode()
    assert 'value="53"' in page and 'data-recorded="174"' in page and 'id="wt_st"' in page
    bad = client.post("/setup/personal", data={"age": "3"}, follow_redirects=True)
    assert b"between" in bad.data
