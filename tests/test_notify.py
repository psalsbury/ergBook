"""
Tests for notify.py — email notifications for badges, lifetime-metres
milestones, and virtual journey completions, plus the
check_journey_completions() integration point in blueprints/gamification.py.

Uses the sent_messages fixture (conftest.py) to inspect composed emails
via Flask-Mail's email_dispatched signal, without opening an SMTP
connection.
"""

from datetime import date, timedelta
from unittest.mock import patch, MagicMock

from models import db, Badge, Journey
import notify


# --------------------------------------------------------------------------- #
#  lifetime_meters()                                                          #
# --------------------------------------------------------------------------- #

def test_lifetime_meters_empty(full_app_ctx):
    assert notify.lifetime_meters() == 0


def test_lifetime_meters_sums_rower_workouts(full_app_ctx, full_make_workout):
    full_make_workout(id=1, distance_meters=2000, time_seconds=480)
    full_make_workout(id=2, distance_meters=5000, time_seconds=1200)
    assert notify.lifetime_meters() == 7000


def test_lifetime_meters_counts_every_machine(full_app_ctx, full_make_workout):
    # Concept2's own lifetime total includes SkiErg and BikeErg metres.
    full_make_workout(id=1, distance_meters=2000, time_seconds=480)
    full_make_workout(id=2, distance_meters=9000, time_seconds=1200, workout_type="bike")
    assert notify.lifetime_meters() == 11000


# --------------------------------------------------------------------------- #
#  notify_badges()                                                            #
# --------------------------------------------------------------------------- #

def test_notify_badges_empty_list_is_noop(sent_messages):
    notify.notify_badges([])
    assert sent_messages == []


def test_notify_badges_unknown_key_is_noop(full_app_ctx, sent_messages):
    notify.notify_badges(["not-a-real-badge-key"])
    assert sent_messages == []


def test_notify_badges_sends_summary(full_app_ctx, sent_messages):
    # seed_badges() already populated the table at app creation.
    badge = Badge.query.filter_by(badge_key="first_100k").first()
    assert badge is not None

    notify.notify_badges(["first_100k"])

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "1 badge earned" in msg.subject
    assert badge.badge_name in msg.body
    assert badge.badge_desc in msg.body


def test_notify_badges_plural_subject_for_multiple(full_app_ctx, sent_messages):
    notify.notify_badges(["first_100k", "week_warrior"])

    assert len(sent_messages) == 1
    assert "2 badges earned" in sent_messages[0].subject


def test_notify_skips_when_no_recipient_configured(full_app, sent_messages):
    full_app.config["NOTIFY_EMAIL"] = ""
    with full_app.app_context():
        notify.notify_badges(["first_100k"])
    assert sent_messages == []


# --------------------------------------------------------------------------- #
#  check_and_notify_milestone()                                               #
# --------------------------------------------------------------------------- #

def test_milestone_not_crossed_is_noop(full_app_ctx, sent_messages):
    notify.check_and_notify_milestone(50_000, 99_000)
    assert sent_messages == []


def test_milestone_crossed_single(full_app_ctx, sent_messages):
    notify.check_and_notify_milestone(90_000, 120_000)

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "100k" in msg.subject
    assert "120,000" in msg.body


def test_milestone_boundary_counts_as_crossed(full_app_ctx, sent_messages):
    """before < m <= after — landing exactly on the threshold still counts."""
    notify.check_and_notify_milestone(99_999, 100_000)
    assert len(sent_messages) == 1


def test_milestone_crossing_from_exactly_on_threshold_does_not_recount(full_app_ctx, sent_messages):
    """Starting exactly at a milestone must not re-fire for that same one."""
    notify.check_and_notify_milestone(100_000, 100_500)
    assert sent_messages == []


def test_milestone_multiple_crossed_in_one_email(full_app_ctx, sent_messages):
    notify.check_and_notify_milestone(50_000, 600_000)

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "500k" in msg.subject  # headline is the highest one crossed
    assert "100k" in msg.body
    assert "250k" in msg.body
    assert "500k" in msg.body


# --------------------------------------------------------------------------- #
#  notify_job_failure()                                                       #
# --------------------------------------------------------------------------- #

def test_notify_job_failure_sends_an_email(full_app_ctx, sent_messages):
    notify.notify_job_failure("Nightly C2 sync", "C2 API returned 401")

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "Nightly C2 sync" in msg.subject
    assert "failed" in msg.subject.lower()
    assert "C2 API returned 401" in msg.body


def test_notify_job_failure_skips_when_no_recipient_configured(full_app, sent_messages):
    full_app.config["NOTIFY_EMAIL"] = ""
    with full_app.app_context():
        notify.notify_job_failure("Nightly database backup", "disk full")
    assert sent_messages == []


# --------------------------------------------------------------------------- #
#  notify_journey_complete()                                                  #
# --------------------------------------------------------------------------- #

def test_notify_journey_complete(full_app_ctx, sent_messages):
    journey = Journey(
        route_key="channel",
        start_date=date.today() - timedelta(days=60),
        completed=True,
        completed_date=date.today(),
    )
    db.session.add(journey)
    db.session.commit()

    notify.notify_journey_complete("channel", journey)

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "English Channel" in msg.subject
    assert str(journey.start_date) in msg.body
    assert str(journey.completed_date) in msg.body


def test_notify_journey_complete_unknown_route_key_uses_key_itself(full_app_ctx, sent_messages):
    journey = Journey(route_key="nile", start_date=date.today(), completed=True, completed_date=date.today())
    db.session.add(journey)
    db.session.commit()

    notify.notify_journey_complete("nile", journey)

    assert "nile" in sent_messages[0].subject


# --------------------------------------------------------------------------- #
#  _send() — multi-channel fan-out (ntfy / Discord / generic webhook)         #
# --------------------------------------------------------------------------- #

def test_send_skips_extra_channels_when_not_configured(full_app_ctx, sent_messages):
    with patch("notify.requests.post") as mock_post:
        notify.notify_job_failure("Nightly C2 sync", "boom")

    assert len(sent_messages) == 1   # NOTIFY_EMAIL is configured by the full_app fixture
    mock_post.assert_not_called()


def test_send_fans_out_to_every_configured_channel(full_app_ctx, sent_messages):
    full_app_ctx.config["NOTIFY_NTFY_TOPIC"] = "row-tracker-test"
    full_app_ctx.config["NOTIFY_DISCORD_WEBHOOK_URL"] = "https://discord.example/webhook"
    full_app_ctx.config["NOTIFY_WEBHOOK_URL"] = "https://hooks.example/generic"

    with patch("notify.requests.post") as mock_post:
        notify.notify_job_failure("Nightly C2 sync", "boom")

    assert len(sent_messages) == 1
    assert mock_post.call_count == 3
    urls_called = [call.args[0] for call in mock_post.call_args_list]
    assert "https://ntfy.sh/row-tracker-test" in urls_called
    assert "https://discord.example/webhook" in urls_called
    assert "https://hooks.example/generic" in urls_called


def test_send_channel_failure_does_not_block_others(full_app_ctx, sent_messages):
    """A broken webhook must not prevent ntfy/Discord/email from still firing."""
    full_app_ctx.config["NOTIFY_NTFY_TOPIC"] = "row-tracker-test"
    full_app_ctx.config["NOTIFY_WEBHOOK_URL"] = "https://hooks.example/generic"

    def _raise_for_webhook(url, **kwargs):
        if url == "https://hooks.example/generic":
            raise ConnectionError("unreachable")
        return MagicMock()   # ntfy call "succeeds" — has a no-op raise_for_status()

    with patch("notify.requests.post", side_effect=_raise_for_webhook) as mock_post:
        notify.notify_job_failure("Nightly C2 sync", "boom")

    assert len(sent_messages) == 1        # email still sent
    assert mock_post.call_count == 2      # ntfy attempted, webhook attempted (and raised)


def test_send_warns_and_sends_nothing_when_no_channel_configured(full_app, sent_messages):
    full_app.config["NOTIFY_EMAIL"] = ""
    with full_app.app_context():
        with patch("notify.requests.post") as mock_post:
            notify.notify_job_failure("Nightly C2 sync", "boom")

    assert sent_messages == []
    mock_post.assert_not_called()


# --------------------------------------------------------------------------- #
#  check_journey_completions() — blueprints/gamification.py integration       #
# --------------------------------------------------------------------------- #

def test_check_journey_completions_fires_on_completion(full_app_ctx, full_make_workout, sent_messages):
    from blueprints.gamification import check_journey_completions
    from journeys_data import JOURNEYS_BY_KEY
    RHINE_TOTAL_M = JOURNEYS_BY_KEY["channel"]["total_m"]

    journey = Journey(route_key="channel", start_date=date.today(), completed=False)
    db.session.add(journey)
    db.session.commit()

    full_make_workout(id=1, distance_meters=RHINE_TOTAL_M, time_seconds=200_000)

    check_journey_completions()

    assert len(sent_messages) == 1
    assert "English Channel" in sent_messages[0].subject
    assert db.session.get(Journey, journey.id).completed is True


def test_check_journey_completions_no_email_when_not_yet_complete(full_app_ctx, full_make_workout, sent_messages):
    from blueprints.gamification import check_journey_completions

    journey = Journey(route_key="channel", start_date=date.today(), completed=False)
    db.session.add(journey)
    db.session.commit()

    full_make_workout(id=1, distance_meters=1000, time_seconds=300)

    check_journey_completions()

    assert sent_messages == []
    assert db.session.get(Journey, journey.id).completed is False


def test_check_journey_completions_skips_already_completed(full_app_ctx, sent_messages):
    from blueprints.gamification import check_journey_completions

    journey = Journey(
        route_key="channel",
        start_date=date.today() - timedelta(days=1),
        completed=True,
        completed_date=date.today(),
    )
    db.session.add(journey)
    db.session.commit()

    check_journey_completions()

    assert sent_messages == []


def test_check_journey_completions_no_active_journeys_is_noop(full_app_ctx, sent_messages):
    from blueprints.gamification import check_journey_completions
    check_journey_completions()
    assert sent_messages == []


# --------------------------------------------------------------------------- #
#  notify_weekly_digest()                                                     #
# --------------------------------------------------------------------------- #

def test_weekly_digest_sends_even_with_no_activity(full_app_ctx, sent_messages):
    """Unlike every other notify_* function, this fires every week on
    schedule regardless of whether anything happened."""
    notify.notify_weekly_digest()
    assert len(sent_messages) == 1
    assert "0m this week" in sent_messages[0].subject


def test_weekly_digest_summarizes_the_week(full_app_ctx, full_make_workout, sent_messages):
    full_make_workout(id=1, distance_meters=5000, time_seconds=1200, workout_date=date.today())
    full_make_workout(id=2, distance_meters=2000, time_seconds=480, workout_date=date.today() - timedelta(days=1))

    notify.notify_weekly_digest()

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "7,000m this week" in msg.subject
    assert "2 sessions" in msg.body


def test_weekly_digest_excludes_workouts_outside_the_7_day_window(full_app_ctx, full_make_workout, sent_messages):
    full_make_workout(id=1, distance_meters=5000, time_seconds=1200, workout_date=date.today() - timedelta(days=10))

    notify.notify_weekly_digest()

    assert "0m this week" in sent_messages[0].subject


def test_weekly_digest_includes_pbs_achieved_this_week(full_app_ctx, sent_messages):
    from models import PersonalBest
    db.session.add(PersonalBest(category="2000m", value_seconds=420, achieved_date=date.today()))
    db.session.commit()

    notify.notify_weekly_digest()

    assert "New PBs this week" in sent_messages[0].body
    assert "2000m" in sent_messages[0].body


def test_weekly_digest_includes_next_badge_eta_when_projectable(full_app_ctx, full_make_workout, sent_messages):
    # 28 days of steady volume gives weekly_avg_meters() something to project from.
    for i in range(28):
        full_make_workout(id=i + 1, distance_meters=10_000, time_seconds=2400,
                           workout_date=date.today() - timedelta(days=i))

    notify.notify_weekly_digest()

    assert "Next badge:" in sent_messages[0].body
