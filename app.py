"""
Ergbook — Flask application factory.
Single container, single port (7376), three Blueprint modules.
"""

import os
import secrets
import logging
from flask import Flask, Response, render_template
from flask_mail import Mail
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import inspect, text
from models import db

# Without a handler, module-level loggers (scheduler.py, badge_engine.py,
# pb_engine.py, c2_api.py) fall back to Python's "last resort" handler,
# which only prints WARNING and above — so a nightly sync/backup success,
# or the specific error behind a failure, would never reach `docker compose
# logs`. This makes the scheduler's nightly jobs actually observable.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

mail = Mail()
csrf = CSRFProtect()
logger = logging.getLogger(__name__)


def _sync_schema():
    """
    Add any model column missing from the live database.

    db.create_all() only creates missing TABLES, never alters existing
    ones — every nullable column this app has added post-launch
    (rest_distance_meters, rest_time_seconds, stroke_count,
    heart_rate_max, ...) has needed a manual ALTER TABLE against every
    already-running instance. This makes that step automatic and
    idempotent instead. SQLite ADD COLUMN only — no renames, drops, or
    type changes, which covers every case this app has actually hit.
    """
    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    for table in db.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue   # brand-new table — create_all() already made it
        existing_cols = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_cols:
                continue
            if not column.nullable and column.default is None:
                logger.error(
                    f"Schema sync: {table.name}.{column.name} is NOT NULL with no "
                    f"default — needs a dedicated backfill script, skipping."
                )
                continue
            col_type = column.type.compile(db.engine.dialect)
            db.session.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'))
            logger.info(f"Schema sync: added {table.name}.{column.name}")
    db.session.commit()


def _backfill_started_at():
    """Fill Workout.started_at for rows synced before it existed, from the stored C2 payload."""
    from models import Workout
    from c2_api import parse_started_at
    n = 0
    for w in Workout.query.filter(Workout.started_at.is_(None), Workout.raw_json.isnot(None)).all():
        ts = parse_started_at((w.raw_json or {}).get("date"))
        if ts:
            w.started_at = ts
            n += 1
    if n:
        db.session.commit()
        logger.info(f"Backfilled started_at on {n} workouts")


def _read_version(app) -> str:
    """Read the app's SemVer string from the VERSION file at repo root."""
    try:
        with open(os.path.join(app.root_path, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return "0.0.0-dev"


def create_app():
    app = Flask(__name__)

    # ------------------------------------------------------------------ config
    app.config["VERSION"] = _read_version(app)
    app.jinja_env.globals["app_version"] = app.config["VERSION"]
    # Product name shown in titles, the nav and notification emails.
    app.config["APP_NAME"] = os.environ.get("APP_NAME", "").strip() or "Ergbook"
    app.jinja_env.globals["app_name"] = app.config["APP_NAME"]
    # Map tiles for the journey maps. Default is OpenStreetMap (loads from the internet);
    # set MAP_TILE_URL=off for a fully offline install (the route is drawn on a plain background).
    app.config["MAP_TILE_URL"] = os.environ.get("MAP_TILE_URL", "").strip() or "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
    app.jinja_env.globals["map_tile_url"] = app.config["MAP_TILE_URL"]
    # Feedback form: off unless an address to send it to is configured.
    app.config["FEEDBACK_EMAIL"] = os.environ.get("FEEDBACK_EMAIL", "").strip()
    app.jinja_env.globals["feedback_enabled"] = bool(app.config["FEEDBACK_EMAIL"])
    # Who to contact about this install. Shown in the FAQ and footer; empty = not shown.
    app.config["CONTACT_EMAIL"] = os.environ.get("CONTACT_EMAIL", "").strip()
    app.jinja_env.globals["contact_email"] = app.config["CONTACT_EMAIL"]

    # TESTING must be set before mail.init_app() below — Flask-Mail defaults
    # MAIL_SUPPRESS_SEND to app.testing, which is how the test suite hits
    # /feedback/submit without opening a real SMTP connection.
    app.config["TESTING"] = os.environ.get("TESTING", "").lower() == "true"

    # DATABASE_PATH lets the test suite point this at a throwaway file
    # instead of the real database — unset in Docker/production, so the
    # default path there is unchanged.
    db_path = os.environ.get("DATABASE_PATH") or os.path.join(app.root_path, "data", "row_tracker.db")
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # SECRET_KEY signs session cookies and (as of CSRFProtect, below) CSRF
    # tokens. A fixed fallback checked into a public repo would be a known
    # secret to anyone reading the source, defeating both. Fall back to a
    # random one-time key instead — the app still works if .env is
    # misconfigured, just with sessions/CSRF tokens that reset on restart.
    secret_key = os.environ.get("SECRET_KEY")
    if not secret_key:
        # No .env needed: make a key once and keep it beside the database, so
        # a bare "docker compose up" install keeps its sessions across restarts.
        key_file = os.path.join(os.path.dirname(db_path), ".secret_key")
        try:
            if os.path.exists(key_file):
                secret_key = open(key_file).read().strip()
            if not secret_key:
                secret_key = secrets.token_hex(32)
                os.makedirs(os.path.dirname(key_file), exist_ok=True)
                fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(secret_key)
        except OSError:
            secret_key = secret_key or secrets.token_hex(32)
            app.logger.warning("SECRET_KEY not set and the data folder isn't writable: sessions reset on restart.")
    app.config["SECRET_KEY"] = secret_key

    # -------------------------------------------------------------------- mail
    app.config["MAIL_SERVER"]         = "smtp.gmail.com"
    app.config["MAIL_PORT"]           = 587
    app.config["MAIL_USE_TLS"]        = True
    app.config["MAIL_USERNAME"]       = os.environ.get("MAIL_USERNAME", "")
    app.config["MAIL_PASSWORD"]       = os.environ.get("MAIL_PASSWORD", "")
    app.config["MAIL_DEFAULT_SENDER"] = os.environ.get("MAIL_USERNAME", "")

    # Where badge/milestone/journey-completion notifications get sent —
    # defaults to MAIL_USERNAME (the athlete's own inbox) rather than the
    # feedback form's FEEDBACK_EMAIL, which is for incoming support mail.
    app.config["NOTIFY_EMAIL"] = os.environ.get("NOTIFY_EMAIL") or os.environ.get("MAIL_USERNAME", "")

    # Additional notification channels (notify.py) — each is independently
    # optional; set any subset to fan the same notifications out to them
    # alongside or instead of email.
    app.config["NOTIFY_NTFY_TOPIC"]          = os.environ.get("NOTIFY_NTFY_TOPIC", "")
    app.config["NOTIFY_DISCORD_WEBHOOK_URL"] = os.environ.get("NOTIFY_DISCORD_WEBHOOK_URL", "")
    app.config["NOTIFY_WEBHOOK_URL"]         = os.environ.get("NOTIFY_WEBHOOK_URL", "")

    # Weekly training summary (Sunday evening) — off by default, unlike the
    # achievement pings above, since it's a recurring email regardless of
    # activity rather than something triggered by an event.
    app.config["NOTIFY_WEEKLY_DIGEST"] = os.environ.get("NOTIFY_WEEKLY_DIGEST", "false").lower() == "true"

    # Feature flags (read from .env via Docker)
    app.config["USE_AI_WOD"] = os.environ.get("USE_AI_WOD", "false").lower() == "true"
    # Optional AI "coach's read" synthesis on the Insights page. Off by default;
    # the deterministic insight cards render with or without it.
    app.config["USE_AI_INSIGHTS"] = os.environ.get("USE_AI_INSIGHTS", "false").lower() == "true"
    app.config["ANTHROPIC_API_KEY"] = os.environ.get("ANTHROPIC_API_KEY", "")

    # Background scheduler (nightly C2 sync, PB recalc, badge eval, DB backup).
    # On by default. Set RUN_SCHEDULER=false on a dev instance so it doesn't run
    # the nightly jobs — and fire duplicate notification emails — alongside the
    # production server that owns the live data.
    app.config["RUN_SCHEDULER"] = os.environ.get("RUN_SCHEDULER", "true").lower() == "true"

    # In-memory cache of the heavy Stats calculations (see stats_engine.cached).
    app.config["STATS_CACHE"] = (not app.testing) and os.environ.get("STATS_CACHE", "true").lower() != "false"

    # Optional password for the whole app (blueprints/auth.py). Empty = no login.
    app.config["APP_PASSWORD"] = os.environ.get("APP_PASSWORD", "")
    app.jinja_env.globals["auth_enabled"] = bool(app.config["APP_PASSWORD"])
    app.config["PERMANENT_SESSION_LIFETIME"] = 60 * 60 * 24 * 30
    app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "false").lower() == "true"

    # Workouts are read-only by default: no deleting, no notes. Set
    # ALLOW_WORKOUT_EDITS=true in .env to bring both back.
    app.config["ALLOW_WORKOUT_EDITS"] = os.environ.get("ALLOW_WORKOUT_EDITS", "false").lower() == "true"

    # Optional personal settings for the Stats pages (see stats_engine.py).
    def _num(name):
        try:
            v = float(os.environ.get(name, ""))
            return v if v > 0 else None
        except ValueError:
            return None
    max_hr = _num("MAX_HR")
    app.config["MAX_HR"]    = int(max_hr) if max_hr else None
    app.config["WEIGHT_KG"] = _num("WEIGHT_KG")

    # Challenge targets (Achievements page); defaults match the original app.
    def _int_env(name, default):
        try:
            v = int(float(os.environ.get(name, "")))
            return v if v > 0 else default
        except ValueError:
            return default
    app.config["CHALLENGE_QUARTER_METRES"]   = _int_env("CHALLENGE_QUARTER_METRES", 200_000)
    app.config["CHALLENGE_MONTH_METRES"]     = _int_env("CHALLENGE_MONTH_METRES", 80_000)
    app.config["CHALLENGE_SESSIONS_30_DAYS"] = _int_env("CHALLENGE_SESSIONS_30_DAYS", 15)

    # C2 API credentials (populated once API key is approved)
    app.config["C2_CLIENT_ID"]     = os.environ.get("C2_CLIENT_ID", "")
    app.config["C2_CLIENT_SECRET"] = os.environ.get("C2_CLIENT_SECRET", "")
    app.config["C2_REFRESH_TOKEN"] = os.environ.get("C2_REFRESH_TOKEN", "")

    # CSRF tokens default to a 1-hour time limit, after which a POST from a
    # long-open page (e.g. clicking Sync on a dashboard left open all day)
    # fails with a 400 "token expired". For a single-user self-hosted tracker
    # that expiry is pure UX friction — the token stays session-bound either
    # way, which is the real CSRF protection. Disable the time limit.
    app.config["WTF_CSRF_TIME_LIMIT"] = None

    # No login, so the session cookie only carries the CSRF token — still,
    # keep it out of cross-site requests explicitly rather than relying on
    # each browser's default.
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    # Upper bound on any request body (CSV imports are the only uploads).
    # A season export is well under 5 MB; this just stops a runaway or
    # malicious upload from being buffered into memory in full.
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024

    # ---------------------------------------------------------- init extensions
    db.init_app(app)
    mail.init_app(app)
    csrf.init_app(app)

    with app.app_context():
        db.create_all()
        _sync_schema()
        _backfill_started_at()

        # Badge rows must exist before evaluate_badges() has anything to
        # check against — seed_badges() never ran anywhere in the app
        # before, so the badges table was always empty. Both are
        # idempotent and cheap, safe to run on every startup.
        from badge_engine import seed_badges, evaluate_badges
        seed_badges()
        evaluate_badges()

    # --------------------------------------------------------------- blueprints
    from blueprints.tracker import tracker_bp, hr_zone_class, hr_zone_name
    from blueprints.wod import wod_bp
    from blueprints.gamification import gamification_bp
    from blueprints.feedback import feedback_bp
    from blueprints.stats import stats_bp
    from blueprints.auth import auth_bp
    from blueprints.setup import setup_bp
    from blueprints.settings import settings_bp

    app.register_blueprint(tracker_bp)

    # Jinja2 filters for heart rate zone display in workout_detail.html
    app.jinja_env.filters['hr_zone_class'] = hr_zone_class
    app.jinja_env.filters['hr_zone_name']  = hr_zone_name
    app.register_blueprint(wod_bp)
    app.register_blueprint(gamification_bp)
    app.register_blueprint(feedback_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(setup_bp)
    app.register_blueprint(settings_bp)

    # Served from the root path (not /static/js/sw.js) so its default scope
    # covers the whole app — a service worker can only control pages under
    # the path it's served from unless the server opts in via a response
    # header, which send_from_directory doesn't set.
    #
    # Rendered from a Jinja template (not send_from_directory) so CACHE_NAME
    # inside it can embed app_version — every release then invalidates the
    # old static-asset cache automatically instead of browsers that already
    # installed the PWA silently keeping stale CSS/JS forever.
    @app.route("/sw.js")
    def service_worker():
        response = Response(render_template("sw.js"), mimetype="application/javascript")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    # Baseline browser hardening on every response. No full CSP: templates
    # use inline scripts and the journey maps load external tiles, so a
    # meaningful policy needs those refactored first.
    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        return response

    # A mistyped or stale-bookmarked URL otherwise fell through to Flask's
    # raw unstyled Werkzeug "Not Found" page — no nav, no theme, no way
    # back into the app.
    @app.errorhandler(404)
    def not_found(error):
        return render_template("404.html"), 404

    # ---------------------------------------------------------------- scheduler
    # Skipped under TESTING — a real BackgroundScheduler thread has no
    # business running against a throwaway test database, and every test
    # that builds its own app via the factory would otherwise leak one.
    # Also skipped when RUN_SCHEDULER=false (dev instances that shouldn't run
    # the nightly jobs against the production server's live data).
    if not app.testing and app.config["RUN_SCHEDULER"]:
        from scheduler import init_scheduler
        init_scheduler(app)
    elif not app.testing:
        app.logger.info("Scheduler disabled (RUN_SCHEDULER=false) — nightly jobs will not run.")

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(host="0.0.0.0", port=7376, debug=False)
