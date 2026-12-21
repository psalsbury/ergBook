"""
Concept2 Logbook API Client — Phase 1C
========================================
Concept2 issues a non-expiring bearer token, stored in .env as
C2_REFRESH_TOKEN — used directly as the Authorization header on every
request, no OAuth token exchange or rotation involved.

Endpoints used:
  GET  /api/users/me/results           — paginated workout list (read-only)
  GET  /api/users/me/results/{id}/strokes — per-stroke detail for one workout,
                                             fetched on demand (see get_stroke_data)

Scopes: user:read, results:read
"""

import logging
import time
from datetime import datetime, date, timedelta

import requests

logger = logging.getLogger(__name__)

C2_BASE_URL   = "https://log.concept2.com"
TOKEN_URL     = f"{C2_BASE_URL}/oauth/access_token"
RESULTS_URL   = f"{C2_BASE_URL}/api/users/me/results"
PAGE_SIZE     = 100
SYNC_LOOKBACK_DAYS = 30   # re-check this far back on every sync; catches late uploads

# C2's API returns occasional bare 5xx errors under normal conditions (seen
# in production, not just under load) — retried a few times with a short
# backoff before giving up, rather than failing the whole nightly sync (and
# paging the user) over what's usually a transient blip.
MAX_PAGE_RETRIES = 5
RETRY_BACKOFF_SECONDS = 5


class C2ApiClient:
    """
    Concept2 Logbook API client.
    Instantiated with credentials from app config.
    """

    def __init__(self, client_id: str, client_secret: str, refresh_token: str):
        self.client_id     = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.access_token  = None
        # Set by get_results() when the API call itself fails (bad token,
        # network error) — distinct from a call that succeeded and simply
        # returned zero results. Without this, an expired/bad token looks
        # identical to "already up to date" to every caller.
        self.last_error    = None

    def is_configured(self) -> bool:
        # Only the bearer token is actually used on requests; the id/secret are optional.
        return bool(self.refresh_token)

    @classmethod
    def from_app(cls, app=None):
        """
        Build a client from the running app's settings. A token in .env wins; otherwise
        the one saved on the Setup page (stored in the database) is used.
        """
        from flask import current_app
        app = app or current_app
        token = app.config.get("C2_REFRESH_TOKEN", "")
        if not token:
            try:
                from models import get_setting
                token = get_setting("c2_token", "")
            except Exception:                      # no table yet, or outside a context
                token = ""
        return cls(app.config.get("C2_CLIENT_ID", ""), app.config.get("C2_CLIENT_SECRET", ""), token)

    def check_connection(self):
        """(ok, message): ask Concept2 who this token belongs to."""
        if not self.is_configured():
            return False, "No token entered."
        try:
            resp = requests.get(f"{C2_BASE_URL}/api/users/me", headers={"Authorization": f"Bearer {self.refresh_token}"}, timeout=20)
        except requests.RequestException as e:
            return False, f"Could not reach Concept2: {e}"
        if resp.status_code in (401, 403):
            return False, "Concept2 rejected that token. Check you copied all of it."
        if resp.status_code != 200:
            return False, f"Concept2 answered with an error ({resp.status_code}). Try again shortly."
        try:
            who = (resp.json().get("data") or {})
            name = " ".join(x for x in (who.get("first_name"), who.get("last_name")) if x) or who.get("username") or "your account"
        except ValueError:
            name = "your account"
        return True, name

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    def refresh_access_token(self) -> bool:
        """
        Concept2 issued a non-expiring bearer token directly.
        No token exchange needed — use it as-is.
        """
        if not self.is_configured():
            logger.error("C2 credentials not configured.")
            return False

        self.access_token = self.refresh_token
        logger.info("Using pre-issued C2 bearer token directly.")
        return True

    def _get_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.access_token}"}

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------

    def get_results(self, since_date=None, machine: str = "rower") -> list:
        """
        Fetch all workout results, paginating until exhausted.
        since_date: date object — only fetch results on or after this date.
        machine: Concept2 machine type to fetch ("rower", "skierg", "bike").
        Returns list of raw result dicts from the API.
        """
        self.last_error = None

        if not self.access_token:
            if not self.refresh_access_token():
                self.last_error = "Could not obtain a C2 access token — check C2_CLIENT_ID/C2_CLIENT_SECRET/C2_REFRESH_TOKEN."
                return []

        results = []
        page    = 1
        total_rower = None

        while True:
            params = {"per_page": PAGE_SIZE, "page": page, "type": machine}
            if since_date:
                params["from"] = since_date.isoformat()

            data = None
            page_error = None
            for attempt in range(1, MAX_PAGE_RETRIES + 1):
                try:
                    resp = requests.get(
                        RESULTS_URL,
                        headers=self._get_headers(),
                        params=params,
                        timeout=30,
                    )
                    if resp.status_code == 401:
                        logger.error("C2 API returned 401 — check that C2_REFRESH_TOKEN in .env is correct.")
                        self.last_error = "C2 API returned 401 (unauthorized) — check that C2_REFRESH_TOKEN in .env is correct."
                        return results

                    resp.raise_for_status()
                    data = resp.json()
                    page_error = None
                    break
                except requests.RequestException as e:
                    page_error = e
                    if attempt < MAX_PAGE_RETRIES:
                        logger.warning(f"C2 API request failed (page {page}, attempt {attempt}/{MAX_PAGE_RETRIES}): {e} — retrying")
                        time.sleep(RETRY_BACKOFF_SECONDS)

            if page_error is not None:
                logger.error(f"C2 API request failed (page {page}) after {MAX_PAGE_RETRIES} attempts: {page_error}")
                self.last_error = f"C2 API request failed: {page_error}"
                break

            page_data = data.get("data", [])
            results.extend(page_data)

            # Pagination — C2 nests it under meta.pagination.total_pages, not
            # meta.last_page. Reading the wrong key silently capped every
            # sync at page 1 (100 results); harmless for nightly incremental
            # syncs (rarely >100 new results) but would have quietly dropped
            # data after any outage long enough to queue up more than that.
            pagination = data.get("meta", {}).get("pagination", {})
            if page == 1:
                total_rower = pagination.get("total")
            last_page = pagination.get("total_pages", 1)
            if page >= last_page:
                break
            page += 1

        logger.info(f"Fetched {len(results)} results from C2 API.")
        if machine == "rower":
            self._warn_if_non_rower_results_exist(since_date, total_rower)
        return results

    def _warn_if_non_rower_results_exist(self, since_date, total_rower):
        """
        The type=rower filter in get_results() is applied server-side, so
        Ergbook never even sees non-rower results (bikeerg, skierg, etc.)
        in the paginated response — this makes that gap visible in the logs
        instead of invisible. One extra lightweight request (per_page=1, no
        type filter) reads the total result count across every machine
        type; if it's higher than the rower-only total, something real was
        excluded from this sync. Best-effort: a failure here never affects
        the sync itself, since the results have already been returned.
        """
        if total_rower is None:
            return
        try:
            params = {"per_page": 1, "page": 1}
            if since_date:
                params["from"] = since_date.isoformat()
            resp = requests.get(RESULTS_URL, headers=self._get_headers(), params=params, timeout=30)
            resp.raise_for_status()
            total_all = resp.json().get("meta", {}).get("pagination", {}).get("total")
        except requests.RequestException as e:
            logger.warning(f"Could not check for non-rower results excluded by sync: {e}")
            return

        if total_all is not None and total_all > total_rower:
            logger.warning(
                f"C2 sync excluded {total_all - total_rower} non-rower result(s) "
                f"({total_all} total vs {total_rower} rower) — check your Logbook for other machine types."
            )

    def get_stroke_data(self, workout_id: int) -> list | None:
        """
        Fetch per-stroke detail for a single workout.

        Deliberately not part of sync_workouts() / get_results() — it's one
        extra API call per workout, so it's called lazily from the workout
        detail page (and cached in Workout.stroke_data) rather than for
        every historical result on every sync.

        Returns a list of stroke dicts in C2's native units — t: tenths of
        a second elapsed, d: cumulative metres, p: tenths of a second per
        500m pace, spm: stroke rate, hr: heart rate — or None on failure.
        """
        if not self.access_token:
            if not self.refresh_access_token():
                return None

        url = f"{C2_BASE_URL}/api/users/me/results/{workout_id}/strokes"
        try:
            resp = requests.get(url, headers=self._get_headers(), timeout=30)
            resp.raise_for_status()
            return resp.json().get("data", [])
        except requests.RequestException as e:
            logger.error(f"C2 stroke-data request failed for workout {workout_id}: {e}")
            return None

    # ------------------------------------------------------------------
    # Sync
    # ------------------------------------------------------------------

    def sync_workouts(self, app=None, since=None) -> dict:
        """
        Sync workouts from C2 API into the local database.

        - First run: fetches all historical results
        - Subsequent runs: fetch from 30 days before the newest workout we hold
        - since=<date>: re-fetch everything from that date (adds anything missing and refreshes rows corrected on Concept2; CSV rows and notes are kept)

        Returns summary dict: {inserted, skipped, errors}
        Requires Flask app context.
        """
        from models import db, Workout, DeletedWorkout, utcnow

        if not self.is_configured():
            return {"inserted": 0, "skipped": 0, "errors": 1,
                    "message": "C2 credentials not configured."}

        # Start from the newest *workout date* we hold, minus a safety margin.
        # (Older versions used the last sync/import time, which skipped any
        # workout uploaded to Concept2 late, e.g. rowed offline on Monday,
        # synced from ErgData on Wednesday, and after a CSV import jumped
        # straight to the import date. Duplicates are skipped by ID, so a
        # wide window only costs a few extra rows.)
        latest = (db.session.query(db.func.max(Workout.workout_date))
                  .filter(Workout.workout_type == "rower").scalar())

        since_date = since or ((latest - timedelta(days=SYNC_LOOKBACK_DAYS)) if latest else None)
        logger.info(f"Syncing C2 workouts since: {since_date or 'beginning'}")

        raw_results = self.get_results(since_date=since_date)
        stopped_early = None
        if self.last_error:
            if not raw_results:
                return {"inserted": 0, "skipped": 0, "errors": 1,
                        "message": self.last_error}
            # A page failed part-way through a long history: keep the pages that did arrive
            # (inserting is idempotent) and say so, rather than discarding everything.
            stopped_early = self.last_error
            self.last_error = None

        # SkiErg / BikeErg: stored with their own workout_type so they count towards
        # the lifetime total (as on the Concept2 logbook) but never mix into rowing
        # stats. Each machine has its own window. SYNC_OTHER_MACHINES=false turns it off.
        for machine in other_machines():
            m_latest = (db.session.query(db.func.max(Workout.workout_date))
                        .filter(Workout.workout_type == machine).scalar())
            m_since = since or ((m_latest - timedelta(days=SYNC_LOOKBACK_DAYS)) if m_latest else None)
            extra = self.get_results(since_date=m_since, machine=machine)
            if self.last_error:
                logger.warning(f"Could not fetch {machine} results: {self.last_error}")
                self.last_error = None          # the rowing sync itself is fine
                continue
            for r in extra:
                r.setdefault("type", machine)
            raw_results = raw_results + extra

        if not raw_results:
            return {"inserted": 0, "skipped": 0, "errors": 0,
                    "message": "No new results from C2 API."}

        inserted = 0
        updated  = 0
        skipped  = 0
        errors   = 0
        deleted_ids = {d.id for d in DeletedWorkout.query.all()}

        for result in raw_results:
            try:
                c2_id = result.get("id")
                if not c2_id:
                    errors += 1
                    continue

                # Skip if the user deleted it
                if c2_id in deleted_ids:
                    skipped += 1
                    continue

                existing = db.session.get(Workout, c2_id)
                if existing:
                    # An explicit re-sync (since=...) refreshes a workout that was
                    # corrected on the Concept2 logbook after we first stored it.
                    # CSV rows (no raw_json) and unchanged rows are left alone.
                    if since and existing.raw_json and existing.raw_json != result:
                        fresh = _map_result_to_workout(result)
                        for col in Workout.__table__.columns:
                            if col.name in ("id", "notes"):
                                continue
                            setattr(existing, col.name, getattr(fresh, col.name))
                        existing.stroke_data = None      # refetched on demand
                        updated += 1
                    else:
                        skipped += 1
                    continue

                workout = _map_result_to_workout(result)
                db.session.add(workout)
                inserted += 1

            except Exception as e:
                logger.error(f"Error inserting result {result.get('id')}: {e}")
                errors += 1

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(f"DB commit failed: {e}")
            return {"inserted": 0, "skipped": skipped, "errors": errors + 1,
                    "message": str(e)}

        logger.info(f"Sync complete — inserted: {inserted}, skipped: {skipped}, errors: {errors}")
        if stopped_early:
            return {
                "inserted": inserted, "skipped": skipped, "errors": errors + 1,
                "message": (f"Stopped early after {inserted} new workouts were added "
                            f"({stopped_early}). Run it again to carry on."),
            }
        msg = f"Sync complete. {inserted} new workouts added."
        if updated:
            msg += f" {updated} changed on Concept2 and refreshed."
        return {
            "inserted": inserted,
            "updated":  updated,
            "skipped":  skipped,
            "errors":   errors,
            "message":  msg,
        }


def other_machines() -> list:
    """Extra Concept2 machines to sync, from SYNC_OTHER_MACHINES (default: skierg and bike)."""
    import os
    raw = os.environ.get("SYNC_OTHER_MACHINES", "skierg,bike").strip().lower()
    if raw in ("", "false", "no", "off", "0"):
        return []
    return [m for m in (x.strip() for x in raw.split(",")) if m in ("skierg", "bike") ]


# ------------------------------------------------------------------
# Field mapping — C2 API response → Workout model
# ------------------------------------------------------------------

def parse_started_at(raw):
    """'2026-12-21 08:15:00' -> datetime (local time as Concept2 reports it); None if no time part."""
    try:
        return datetime.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _map_result_to_workout(result: dict):
    """Map a single C2 API result dict to a Workout ORM object."""
    from models import Workout, utcnow

    # C2 returns date as ISO string e.g. "2024-11-15 09:32:00"
    raw_date = result.get("date", "")
    try:
        workout_date = datetime.strptime(raw_date[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        workout_date = date.today()
    started_at = parse_started_at(raw_date)

    # Distance and time — "distance" is work-interval only; C2 tracks light
    # rowing between intervals separately as "rest_distance" (absent/0 for
    # non-interval workouts, so default to 0 rather than leaving it unknown).
    distance_m = result.get("distance", 0) or 0
    rest_distance_m = result.get("rest_distance", 0) or 0
    # C2 time is in tenths of a second. "rest_time" is the rest-interval
    # counterpart to "rest_distance" above — same work/rest split, same reason.
    time_raw      = result.get("time", 0) or 0
    time_s        = round(time_raw / 10) if time_raw else None
    rest_time_raw = result.get("rest_time", 0) or 0
    rest_time_s   = round(rest_time_raw / 10) if rest_time_raw else 0

    # Pace — not provided by C2, calculated from time and distance
    # pace = (time_seconds / distance_meters) * 500
    if time_s and distance_m:
        pace_s = round((time_s / distance_m) * 500)
    else:
        pace_s = None

    # Stroke rate — field is "stroke_rate" at top level
    stroke_rate = result.get("stroke_rate") or None
    if stroke_rate:
        stroke_rate = int(stroke_rate)

    # Calories — field is "calories_total"
    calories = result.get("calories_total") or None
    if calories:
        calories = int(calories)

    # Stroke count — whole-session total, no work/rest split like distance/time.
    stroke_count = result.get("stroke_count") or None
    if stroke_count:
        stroke_count = int(stroke_count)

    # Peak heart rate — a single physiological reading for the session, not
    # additive like distance/time, so no rest counterpart to worry about.
    heart_rate_max = (result.get("heart_rate") or {}).get("max") or None
    if heart_rate_max:
        heart_rate_max = int(heart_rate_max)

    # result["stroke_data"] is just a boolean flag from the results-list
    # endpoint ("per-stroke detail exists on C2 for this workout"), not the
    # actual stroke array — that's stored in raw_json and read via
    # blueprints.tracker's has_stroke_data check. The real array is fetched
    # on demand by C2ApiClient.get_stroke_data() and cached here on first
    # view of the workout detail page, so it starts out empty at sync time.
    return Workout(
        id               = result["id"],
        workout_date     = workout_date,
        started_at       = started_at,
        workout_type     = result.get("type") if result.get("type") in ("skierg", "bike") else "rower",
        time_seconds     = time_s,
        rest_time_seconds = rest_time_s,
        distance_meters  = int(distance_m),
        rest_distance_meters = int(rest_distance_m),
        avg_pace_seconds = pace_s,
        avg_stroke_rate  = stroke_rate,
        total_calories   = calories,
        stroke_count     = stroke_count,
        heart_rate_max   = heart_rate_max,
        stroke_data      = None,
        raw_json         = result,
        synced_at        = utcnow(),
    )
