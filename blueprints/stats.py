"""
Stats blueprint: 2k predictor, best efforts, heart-rate and power charts,
split analysis, year/month totals and the calendar. All computation lives in
stats_engine.py; this file only wires routes to templates.
"""

import json
import logging
from datetime import date

from sqlalchemy.orm.exc import DetachedInstanceError
from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for

import stats_engine as se
from models import db, lifetime_offset, lifetime_total, workout_meters

stats_bp = Blueprint("stats", __name__)
logger = logging.getLogger(__name__)

def lifetime_info(flash_state):
    return {"workouts": workout_meters(), "offset": lifetime_offset(),
            "total": lifetime_total(), "flash": flash_state}


FETCH_BATCH = 15   # stroke-data downloads per click, to stay polite to Concept2


@stats_bp.route("/stats")
def stats_page():
    try:
        return _render_stats()
    except DetachedInstanceError:
        # A cached object outlived its database session; recompute from scratch.
        se.invalidate_cache()
        return _render_stats()


def _render_stats():
    return render_template(
        "tracker/stats.html",
        prediction=se.two_k_prediction(),
        efforts=se.best_efforts(),
        targets=se.realistic_targets(),
        hr=se.hr_analysis(),
        fade=se.fade_summary(),
        power=se.power_summary(),
        totals=se.period_totals(),
        pending_strokes=len(se.uncached_stroke_workouts()),
        fetched=request.args.get("fetched", type=int),
        lifetime=lifetime_info(request.args.get("lifetime")),
        max_hr=se.effective_max_hr(),
        max_hr_from_env=bool(current_app.config.get("MAX_HR")),
    )


@stats_bp.route("/stats/lifetime", methods=["POST"])
def set_lifetime():
    """Set the lifetime total to match the Concept2 logbook (adds catch-up metres)."""
    from models import set_lifetime_total
    raw = request.form.get("total", "").replace(",", "").replace(" ", "").lower().rstrip("m")
    try:
        total = int(raw)
        if total < 0:
            raise ValueError
    except ValueError:
        return redirect(url_for("stats.stats_page", lifetime="bad") + "#lifetime")
    set_lifetime_total(total)
    return redirect(url_for("stats.stats_page", lifetime="ok") + "#lifetime")


@stats_bp.route("/stats/fetch-strokes", methods=["POST"])
def fetch_strokes():
    """Download per-stroke data for a batch of workouts that don't have it yet."""
    from c2_api import C2ApiClient
    client = C2ApiClient(
        client_id=current_app.config.get("C2_CLIENT_ID", ""),
        client_secret=current_app.config.get("C2_CLIENT_SECRET", ""),
        refresh_token=current_app.config.get("C2_REFRESH_TOKEN", ""),
    )
    got = 0
    if client.is_configured():
        for w in se.uncached_stroke_workouts(limit=FETCH_BATCH):
            data = client.get_stroke_data(w.id)
            if data:
                w.stroke_data = data
                got += 1
        db.session.commit()
        se.invalidate_cache()
    return redirect(url_for("stats.stats_page", fetched=got))


@stats_bp.route("/calendar")
def calendar_view():
    raw = request.args.get("month", "")
    today = date.today()
    try:
        y, m = (int(x) for x in raw.split("-"))
        date(y, m, 1)
    except (ValueError, TypeError):
        y, m = today.year, today.month
    cal = se.calendar_month(y, m)
    is_current = (y, m) == (today.year, today.month)
    return render_template("tracker/calendar.html", cal=cal, today=today,
                           next_month=None if is_current else cal["next"],
                           today_key=f"{today.year}-{today.month:02d}")


@stats_bp.route("/charts/heart-rate")
def chart_heart_rate():
    days = request.args.get("days", 365, type=int)
    return render_template("tracker/chart_heart_rate.html", days=days,
                           zones=se.hr_zone_weeks(),
                           max_hr=se.effective_max_hr(),
                           max_hr_from_env=bool(current_app.config.get("MAX_HR")))


@stats_bp.route("/charts/power")
def chart_power():
    days = request.args.get("days", 365, type=int)
    return render_template("tracker/chart_power.html", days=days, power=se.power_summary())


@stats_bp.route("/api/data/hr_efficiency")
def api_hr_efficiency():
    days = request.args.get("days", 365, type=int)
    return jsonify(se.hr_efficiency_series(days=days or None))


@stats_bp.route("/api/data/hr_zones")
def api_hr_zones():
    weeks = min(max(request.args.get("weeks", 26, type=int), 4), 104)
    return jsonify(se.hr_zone_weeks(weeks))


@stats_bp.route("/api/data/power")
def api_power():
    days = request.args.get("days", 365, type=int)
    return jsonify(se.power_series(days=days or None))


@stats_bp.route("/api/data/best_efforts")
def api_best_efforts():
    e = se.best_efforts()
    clean = lambda rows: [{k: (v.isoformat() if isinstance(v, date) else v) for k, v in r.items()} for r in rows]
    return jsonify({"distances": clean(e["distances"]), "times": clean(e["times"])})


@stats_bp.route("/api/data/prediction")
def api_prediction():
    p = se.two_k_prediction()
    return jsonify({"headline": p["headline"], "range": p["range"], "retest": p["retest"],
                    "sources": [{**s, "date": s["date"].isoformat()} for s in p["sources"]]})


@stats_bp.route("/api/data/targets")
def api_targets():
    t = se.realistic_targets()
    return jsonify({"window": t["window"], "since": t["since"].isoformat(),
                    "rows": [{k: (v.isoformat() if isinstance(v, date) else v) for k, v in r.items()} for r in t["rows"]]})


@stats_bp.route("/api/data/hr_analysis")
def api_hr_analysis():
    h = se.hr_analysis()
    if not h:
        return jsonify(None)
    return jsonify({k: v for k, v in h.items() if k in ("with_hr", "total", "pct", "avg_all", "avg_year", "seasons",
                                                       "season_summary", "bands", "lengths", "zones", "max_hr")}
                   | {"top": {"max": h["top"]["max"], "date": h["top"]["workout"].workout_date.isoformat(),
                              "workout_id": h["top"]["workout"].id} if h["top"] else None,
                      "months": [{"month": m["month"], "cells": [{k: v for k, v in c.items()} for c in m["cells"]]}
                                 for m in h["months"]]})


@stats_bp.route("/season")
def season_review_page():
    seasons = se.available_seasons()
    try:
        year = int(request.args.get("season", ""))
    except ValueError:
        year = seasons[0] if seasons else se.season_start_year(date.today())
    return render_template("tracker/season.html", seasons=[(s, se.season_name(s)) for s in seasons],
                           selected=year, review=se.season_review(year), plan=se.next_four_weeks())


@stats_bp.route("/api/data/season")
def api_season():
    try:
        year = int(request.args.get("season", ""))
    except ValueError:
        seasons = se.available_seasons()
        year = seasons[0] if seasons else se.season_start_year(date.today())
    r = se.season_review(year)
    return jsonify(json.loads(json.dumps(r, default=str)))
