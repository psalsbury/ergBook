"""
Settings page: one place to review how this Ergbook is set up (Concept2
connection, sync schedule, personal figures, optional features) and to choose
light or dark mode. Read-only for the setup values: change them on the Setup
page or in .env. Secrets are only ever shown as "set" or "not set".
"""

import os

from flask import Blueprint, current_app, render_template

import stats_engine as se
from blueprints.setup import connection_state
from models import Workout, get_setting, lifetime_offset, lifetime_total

settings_bp = Blueprint("settings", __name__)

KG_PER_LB = 0.45359237


def _yes(flag) -> str:
    return "On" if flag else "Off"


def _set(value) -> str:
    return "Set" if value else "Not set"


def _stones_pounds(kg):
    pounds = kg / KG_PER_LB
    st = int(pounds // 14)
    return f"{st} st {pounds - st * 14:.1f} lb"


def settings_groups() -> list:
    """[(group title, [(label, value, note), ...]), ...] for the Settings page."""
    cfg = current_app.config
    conn = connection_state()
    groups = []

    # --- Concept2 connection and sync schedule ---
    try:
        from scheduler import SCHEDULER_TZ, SYNC_HOUR, SYNC_MINUTE, next_sync_label
        sync_time = f"{SYNC_HOUR:02d}:{SYNC_MINUTE:02d} ({SCHEDULER_TZ})"
        next_sync = next_sync_label() if cfg.get("RUN_SCHEDULER") else None
    except Exception:
        sync_time, next_sync = "unknown", None
    import sync_status
    st = sync_status.get_status()
    last = st.last_success_at.strftime("%d %b %Y %H:%M UTC") if st and st.last_success_at else "never"
    try:
        from c2_api import other_machines
        others = ", ".join(other_machines()) or "none"
    except Exception:
        others = "unknown"
    src = {"env": "token in .env", "setup": "token from the Setup page"}.get(conn["source"], "")
    groups.append(("Concept2", [
        ("Connection", "Connected" if conn["connected"] else "Not connected", src),
        ("Account name", conn["name"] or "not recorded", ""),
        ("Workouts stored", f"{Workout.query.count():,}", ""),
        ("Nightly sync", sync_time, "set with SYNC_HOUR, SYNC_MINUTE and TZ in .env"),
        ("Next automatic sync", next_sync or "scheduler is off", ""),
        ("Last successful sync", last, ""),
        ("Other machines synced", others, "SYNC_OTHER_MACHINES; counted in the lifetime total only"),
    ]))

    # --- About you ---
    kg = se._cfg("WEIGHT_KG")
    max_hr = se._cfg("MAX_HR")
    rec = se.recorded_max_hr()
    age = get_setting("age", "")
    groups.append(("About you", [
        ("Age", age or "not set", "Setup page"),
        ("Weight", f"{kg:g} kg ({_stones_pounds(kg)})" if kg else "not set", "used for watts per kilo"),
        ("Maximum heart rate", f"{max_hr} bpm" if max_hr else "not set (heart-rate zones use fixed bands)",
         "set in .env" if cfg.get("MAX_HR") else ("Setup page" if max_hr else "")),
        ("Highest heart rate in your logbook", f"{rec} bpm" if rec else "none recorded", ""),
        ("Lifetime total", f"{lifetime_total():,} m",
         f"includes {lifetime_offset():,} m of catch-up metres entered on Stats" if lifetime_offset() else ""),
    ]))

    # --- Targets ---
    groups.append(("Challenge targets", [
        ("Quarter distance", f"{cfg.get('CHALLENGE_QUARTER_METRES'):,} m", "CHALLENGE_QUARTER_METRES"),
        ("Month distance", f"{cfg.get('CHALLENGE_MONTH_METRES'):,} m", "CHALLENGE_MONTH_METRES"),
        ("Sessions in 30 days", str(cfg.get("CHALLENGE_SESSIONS_30_DAYS")), "CHALLENGE_SESSIONS_30_DAYS"),
    ]))

    # --- Access, data and features ---
    backup_dir = os.environ.get("BACKUP_COPY_DIR", "").strip()
    groups.append(("Access and data", [
        ("Password login", _yes(cfg.get("APP_PASSWORD")), "APP_PASSWORD"),
        ("Workouts read-only", _yes(not cfg.get("ALLOW_WORKOUT_EDITS")),
         "no deleting, no notes; ALLOW_WORKOUT_EDITS=true changes this"),
        ("Second backup copy", "Set" if backup_dir else "Not set", "BACKUP_COPY_DIR"),
        ("Map tiles", "Off" if (cfg.get("MAP_TILE_URL") or "").lower() == "off" else "On", "MAP_TILE_URL"),
        ("Feedback form", _yes(cfg.get("FEEDBACK_EMAIL")), "FEEDBACK_EMAIL"),
        ("Contact address", cfg.get("CONTACT_EMAIL") or "not set", "CONTACT_EMAIL"),
        ("AI workout text", _yes(cfg.get("USE_AI_WOD")), "USE_AI_WOD"),
        ("AI insights", _yes(cfg.get("USE_AI_INSIGHTS")), "USE_AI_INSIGHTS"),
        ("Anthropic API key", _set(cfg.get("ANTHROPIC_API_KEY")), "only shown as set or not set"),
        ("Stats cache", _yes(cfg.get("STATS_CACHE")), ""),
    ]))

    groups.append(("About", [
        ("Version", cfg.get("VERSION") or "", ""),
        ("App name", cfg.get("APP_NAME") or "", "APP_NAME"),
    ]))
    return groups


@settings_bp.route("/settings")
def settings_page():
    return render_template("settings.html", groups=settings_groups())
