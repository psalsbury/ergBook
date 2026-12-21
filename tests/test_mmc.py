"""Million Meter Club: next physical gift."""
from mmc import GIFTS, next_gift, rower_club_meters


def test_gifts_are_physical_milestones_only():
    assert GIFTS[1_000_000].startswith("Club pin") and "T-shirt" in GIFTS[1_000_000]
    assert "sweatshirt" in GIFTS[10_000_000] and "shorts" in GIFTS[15_000_000]
    assert GIFTS[20_000_000] == "Club pin and sports bag"
    assert "additional" in GIFTS[25_000_000] and 100_000_000 in GIFTS
    assert 2_000_000 not in GIFTS and 3_000_000 not in GIFTS      # certificate-only millions


def test_next_gift_progress():
    g = next_gift(19_826_557)
    assert g["target"] == 20_000_000 and g["label"] == "20M" and g["pct"] == 99.1 and "sports bag" in g["gift"]
    assert g["to_go"] == 173_443 and g["last"]["label"] == "15M"
    assert next_gift(0)["target"] == 1_000_000 and next_gift(0)["last"] is None
    assert next_gift(1_000_000)["target"] == 5_000_000                # at the milestone: next one
    assert next_gift(100_000_000) is None


def test_club_meters_rower_only_plus_offset(full_make_workout, full_app_ctx):
    from models import set_lifetime_total
    full_make_workout(id=1, distance_meters=10_000, time_seconds=2400)
    full_make_workout(id=2, distance_meters=7_000, time_seconds=1500, workout_type="skierg")
    assert rower_club_meters() == 10_000
    set_lifetime_total(1_000_000)                                      # offset = 1,000,000 - 17,000
    assert rower_club_meters() == 10_000 + (1_000_000 - 17_000)


def test_dashboard_shows_next_gift(client, full_make_workout):
    from models import set_lifetime_total
    full_make_workout(id=1, distance_meters=2_000, time_seconds=480)
    set_lifetime_total(19_826_557)
    body = client.get("/").data.decode("utf-8")
    assert "Million Meter Club" in body and "99.1%" in body and "20M" in body and "173,443" in body
    assert "Club pin and sports bag" in body
    assert "to 100M" not in body and "to 25M" not in body              # the old round-number targets are gone


def test_ring_beyond_last_milestone_is_hidden(client, full_make_workout):
    from models import set_lifetime_total
    full_make_workout(id=1, distance_meters=2_000, time_seconds=480)
    set_lifetime_total(100_500_000)
    assert 'class="eb-ring"' not in client.get("/").data.decode("utf-8")


def test_logo_links_home_and_theme_button_moved_to_settings(client):
    page = client.get("/settings").data.decode("utf-8")
    assert 'class="nav-brand" href="/"' in page
    assert "Toggle light/dark mode" not in page                         # sun button removed from the header
    assert 'name="theme" value="system"' in page                        # the choice lives on Settings
