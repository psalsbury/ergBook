"""
Optional password protection.

Set APP_PASSWORD in .env and every page asks for it once (the session lasts
30 days). Leave it empty and the app behaves as before, with no login. Only
one shared password: Ergbook is a single-user app, so there are no accounts.

Exempt from the check: /login, /logout, /healthz (the container health check),
static files and the service worker/manifest, so the log-in page can load its
own styling and the PWA keeps installing.
"""

import hmac
import time
from urllib.parse import urlparse

from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template,
                   request, session, url_for)

auth_bp = Blueprint("auth", __name__)

MAX_FAILURES = 5          # wrong passwords from one address before a pause
LOCKOUT_SECONDS = 300
_FAILURES: dict = {}      # ip -> (count, first_failure_time)

OPEN_ENDPOINTS = {"auth.login", "auth.logout", "auth.healthz", "static", "service_worker"}
OPEN_PATHS = ("/static/", "/sw.js", "/healthz")


def auth_enabled() -> bool:
    return bool(current_app.config.get("APP_PASSWORD"))


def _safe_next(target):
    """Only allow redirecting back to a path on this site."""
    if not target:
        return None
    parts = urlparse(target)
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


def _locked_out(ip):
    entry = _FAILURES.get(ip)
    if not entry:
        return False
    count, first = entry
    if time.time() - first > LOCKOUT_SECONDS:
        _FAILURES.pop(ip, None)
        return False
    return count >= MAX_FAILURES


@auth_bp.before_app_request
def require_login():
    if not auth_enabled():
        return None
    if request.endpoint in OPEN_ENDPOINTS or request.path.startswith(OPEN_PATHS):
        return None
    if session.get("authed"):
        return None
    if request.path.startswith("/api/") or request.is_json or request.method not in ("GET", "HEAD"):
        return jsonify({"error": "Log in required"}), 401
    return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if not auth_enabled():
        return redirect(url_for("tracker.dashboard"))
    error = None
    nxt = _safe_next(request.values.get("next"))
    if request.method == "POST":
        ip = request.remote_addr or "?"
        if _locked_out(ip):
            error = "Too many wrong passwords. Try again in a few minutes."
        else:
            given = request.form.get("password", "")
            if hmac.compare_digest(given.encode(), current_app.config["APP_PASSWORD"].encode()):
                _FAILURES.pop(ip, None)
                session.clear()
                session["authed"] = True
                session.permanent = True
                return redirect(nxt or url_for("tracker.dashboard"))
            count, first = _FAILURES.get(ip, (0, time.time()))
            _FAILURES[ip] = (count + 1, first)
            time.sleep(0.5)                      # slows down guessing
            error = "That password isn't right."
    return render_template("login.html", error=error, next=nxt), (401 if error else 200)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@auth_bp.route("/healthz")
def healthz():
    return "ok", 200, {"Content-Type": "text/plain"}
