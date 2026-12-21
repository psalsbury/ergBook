"""
Setup page: connect Ergbook to a Concept2 logbook (and set heart rate / weight)
from the browser, with no .env editing. Values in .env still win if present.
"""

import logging
import threading

from sqlalchemy import func
from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for

from c2_api import C2ApiClient
from models import Workout, db, get_setting, set_setting

logger = logging.getLogger(__name__)
setup_bp = Blueprint("setup", __name__)

_SYNC_LOCK = threading.Lock()
_STATE = {"running": False, "message": ""}


def connection_state() -> dict:
    env_token = bool(current_app.config.get("C2_REFRESH_TOKEN"))
    db_token = get_setting("c2_token", "")
    token = current_app.config.get("C2_REFRESH_TOKEN") or db_token
    return {
        "connected": bool(token),
        "source": "env" if env_token else ("setup" if db_token else None),
        "hint": f"…{token[-4:]}" if token and len(token) > 8 else None,
        "name": get_setting("c2_name", ""),
    }


def needs_setup() -> bool:
    """True on a brand-new install: no token anywhere and no workouts yet."""
    return not connection_state()["connected"] and Workout.query.count() == 0


def _background_sync(app):
    with app.app_context():
        try:
            from scheduler import nightly_sync
            _STATE["message"] = "Downloading your workouts from Concept2. A long history can take a few minutes."
            nightly_sync()
            _STATE["message"] = "First sync finished."
        except Exception as e:                       # never let a thread die silently
            logger.exception("First sync failed")
            _STATE["message"] = f"The first sync hit a problem: {e}"
        finally:
            _STATE["running"] = False


@setup_bp.route("/setup")
def setup_page():
    return render_template(
        "setup.html", conn=connection_state(), workouts=Workout.query.count(),
        max_hr=get_setting("max_hr", ""), weight=get_setting("weight_kg", ""),
        age=get_setting("age", ""),
        recorded_max_hr=db.session.query(func.max(Workout.heart_rate_max)).filter(Workout.workout_type == "rower").scalar(),
        env_max_hr=bool(current_app.config.get("MAX_HR")), env_weight=bool(current_app.config.get("WEIGHT_KG")),
        password_set=bool(current_app.config.get("APP_PASSWORD")),
    )


@setup_bp.route("/setup/connect", methods=["POST"])
def connect():
    token = (request.form.get("token") or "").strip()
    if not token:
        flash("Paste your Concept2 token first.", "error")
        return redirect(url_for("setup.setup_page"))
    ok, info = C2ApiClient("", "", token).check_connection()
    if not ok:
        flash(info, "error")
        return redirect(url_for("setup.setup_page"))
    set_setting("c2_token", token)
    set_setting("c2_name", info)
    flash(f"Connected to Concept2 as {info}. Downloading your workouts now.", "success")
    app = current_app._get_current_object()
    if _SYNC_LOCK.acquire(blocking=False):
        _STATE["running"] = True
        _STATE["message"] = "Starting…"
        def run():
            try:
                _background_sync(app)
            finally:
                _SYNC_LOCK.release()
        threading.Thread(target=run, daemon=True).start()
    return redirect(url_for("setup.setup_page"))


@setup_bp.route("/setup/disconnect", methods=["POST"])
def disconnect():
    set_setting("c2_token", None)
    set_setting("c2_name", None)
    flash("Disconnected. Your workouts stay; they just won't update until you connect again.", "success")
    return redirect(url_for("setup.setup_page"))


@setup_bp.route("/setup/personal", methods=["POST"])
def personal():
    def number(name, lo, hi):
        raw = (request.form.get(name) or "").strip()
        if not raw:
            return None
        try:
            v = float(raw)
        except ValueError:
            raise ValueError(f"{name.replace('_', ' ')} must be a number")
        if not lo <= v <= hi:
            raise ValueError(f"{name.replace('_', ' ')} must be between {lo} and {hi}")
        return v
    try:
        hr, kg = number("max_hr", 120, 230), number("weight_kg", 30, 250)
        age = number("age", 10, 100)
    except ValueError as e:
        flash(str(e).capitalize() + ".", "error")
        return redirect(url_for("setup.setup_page"))
    set_setting("max_hr", int(hr) if hr else None)
    set_setting("weight_kg", kg)
    set_setting("age", int(age) if age else None)
    try:
        import stats_engine
        stats_engine.invalidate_cache()
    except Exception:
        pass
    flash("Saved.", "success")
    return redirect(url_for("setup.setup_page"))


@setup_bp.route("/setup/status")
def status():
    return jsonify({"running": _STATE["running"], "message": _STATE["message"], "workouts": Workout.query.count()})
