"""Optional password protection."""
import pytest


@pytest.fixture()
def locked(full_app):
    full_app.config["APP_PASSWORD"] = "s3cret"
    full_app.jinja_env.globals["auth_enabled"] = True
    return full_app


def test_no_password_means_no_login(client):
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 302


def test_pages_redirect_to_login_when_locked(locked):
    c = locked.test_client()
    r = c.get("/stats")
    assert r.status_code == 302 and "/login?next=/stats" in r.headers["Location"]
    assert c.get("/api/data/summary").status_code == 401
    assert c.post("/sync").status_code == 401


def test_exempt_paths_stay_open(locked):
    c = locked.test_client()
    assert c.get("/healthz").status_code == 200
    assert c.get("/login").status_code == 200
    assert c.get("/static/css/ergbook.css").status_code == 200
    assert c.get("/sw.js").status_code == 200
    assert c.get("/static/manifest.json").status_code == 200


def test_login_flow_and_logout(locked, monkeypatch):
    import blueprints.auth as auth
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    c = locked.test_client()
    bad = c.post("/login", data={"password": "nope"})
    assert bad.status_code == 401 and b"isn" in bad.data
    ok = c.post("/login", data={"password": "s3cret", "next": "/stats"})
    assert ok.status_code == 302 and ok.headers["Location"].endswith("/stats")
    assert c.get("/stats").status_code == 200
    c.post("/logout")
    assert c.get("/stats").status_code == 302


def test_open_redirect_is_blocked(locked, monkeypatch):
    import blueprints.auth as auth
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    c = locked.test_client()
    for evil in ("https://evil.example/", "//evil.example", "javascript:alert(1)"):
        r = c.post("/login", data={"password": "s3cret", "next": evil})
        assert r.status_code == 302 and "evil" not in r.headers["Location"] and "javascript" not in r.headers["Location"]
        c.post("/logout")


def test_lockout_after_repeated_failures(locked, monkeypatch):
    import blueprints.auth as auth
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    auth._FAILURES.clear()
    c = locked.test_client()
    for _ in range(auth.MAX_FAILURES):
        c.post("/login", data={"password": "x"})
    r = c.post("/login", data={"password": "s3cret"})
    assert r.status_code == 401 and b"Too many" in r.data
    auth._FAILURES.clear()
