<p align="center">
  <img alt="Ergbook" src="static/img/icon-192.png" width="96">
</p>

# Ergbook

[![Tests](https://github.com/psalsbury/ergBook/actions/workflows/tests.yml/badge.svg)](https://github.com/psalsbury/ergBook/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.md)

A self-hosted rowing logbook for Concept2 RowErg athletes. It syncs from the Concept2 Logbook API, tracks personal bests, predicts your 2k, finds your best efforts inside longer pieces, charts heart rate and power, generates daily workouts, and turns your metres into virtual journeys.

Built with Flask, SQLite and Docker. Runs on a home server at a single port.

> **Your server, your credentials, your data.** Ergbook is 100% self-hosted. You run the container and supply your own Concept2 token, so it talks directly to your Concept2 Logbook account. Everything is stored in a SQLite file on your own machine. The exceptions are optional and off by default: AI coaching (sends workout context to Anthropic with your API key), the feedback form (only if you set `FEEDBACK_EMAIL`), and the notification channels you configure.

> **Origin.** Ergbook is a fork of [Row Tracker](https://github.com/dsubtle1/row-tracker) by dsubtle1 (MIT licence), with a new interface, new stats pages and bug fixes. See [CHANGELOG.md](CHANGELOG.md) for what changed and [LICENSE.md](LICENSE.md) for the licence.

---

## Screenshots

![Dashboard](docs/screenshots/dashboard.png)
![Stats](docs/screenshots/stats.png)
![Charts](docs/screenshots/charts.png)

(Screenshots use made-up data.)

---

## Features

**Dashboard**
- Circular gauge for lifetime metres, progress toward the next milestone (100k up through 100M)
- Mini pace-trend and weekly-volume sparklines
- "Your Progress" checklist — every active or completed virtual journey at a glance
- "Journey Map" teaser — a decorative mini map preview of your most-progressed active journey, linking through to its full route page

**Stats** (added in this fork)
- 2k predictor from your recent best pieces, with a retest hint
- Best efforts at any distance or duration, found inside longer pieces too
- Pace fade and split consistency, per piece and over time
- Heart-rate fitness trend (metres per beat) and weekly time in zones, with personal zones from `MAX_HR`
- Power (watts, watts per kilo with `WEIGHT_KG`) and drag-factor charts
- Year-by-year and month-by-month totals, and a calendar view

**Training Data**
- Automatic sync from the Concept2 Logbook API — nightly at 3:00 AM by default (set `SYNC_HOUR` in `.env`), or on demand
- CSV import for seasons rowed before API access existed — upload a Concept2 Logbook export; non-RowErg rows, already-imported duplicates, and genuinely invalid rows (missing/malformed Log ID or Date) are each counted and shown separately, so a real parsing problem can't hide inside ordinary filtering
- Export workout history and personal bests as CSV or JSON, for use outside the app or as a portable backup
- Full workout history with a paginated, filterable list (date range, distance range) and an enriched detail view
- Enriched workout detail — heart rate (min/avg/max/ending with zone classification), per-split breakdown, avg watts, drag factor, stroke count
- Editable free-text notes on any workout — a place for "felt strong today" or "new shoes, different footplate setting"
- Delete a workout from its detail page (e.g. a bad or duplicate sync) — PBs and badges recalculate, and sync/CSV import won't bring it back
- Per-stroke pace & stroke-rate chart on the workout detail page, fetched from Concept2 on first view and cached
- 52-week volume heatmap — click any day to see that session's details
- Head-to-head comparison — pick any two workouts from the list for a split-by-split pace chart side by side
- Unified Day View — a single page for any date pulling together the WOD planned for it, every workout actually synced that day, the actual-vs-planned comparison, any PB achieved, and notes — linked from the dashboard heatmap, the WOD history calendar, and every workout detail page

**Personal Bests**
- 8 categories: 100m, 500m, 1000m, 2000m, 5000m, 10000m, 30min, 60min
- Recalculated automatically after every sync
- Improvement delta vs previous PB
- Stale flag for PBs not tested in 90+ days, tiered so it stays meaningful on long-running
  accounts — an amber "time to test" badge from 90 days to a year, then a quiet "last tested N
  years ago" note beyond that instead of the same alarm treatment on every card forever
- Full progression chart per category — every genuine record-breaking result over time, not just current-vs-previous
- Best Splits leaderboard — your all-time top 10 fastest single splits by /500m pace, from any interval workout with per-split data; CSV-imported workouts lack split data, so the page discloses how many are excluded rather than silently leaving them out

**Charts**
- Pace over time with 10-session rolling average
- Stroke rate vs pace efficiency scatter
- CAWR (acute:chronic workload ratio) load management chart

**Insights**
- Automatic pattern-spotting across your whole history — timing, progress, technique, and habit patterns surfaced as plain-language cards ("Something about Saturdays just clicks", "Your steady rows fly at 20 spm")
- Every insight is gated on a minimum-sample and significance check, so nothing appears until there's enough data to trust it — cards are tagged **Strong pattern** or **Early signal** so a claim never overstates its certainty
- Transparency for the gated ones: below the 60-workout sample floor, a banner shows your progress toward it; a few pattern checks (day-of-week, rest-day effect) that ran but found nothing say so explicitly rather than just staying silent — and never promise an eventual unlock for a pattern that may not exist
- Year-over-year progress and a **Milestones** section of all-time highlights — years rowing, biggest single day, total hours on the erg, longest streak
- Actionable recommendations on the strongest patterns, some linking straight into the WOD generator
- Optional AI "coach's read" (`USE_AI_INSIGHTS=true` + `ANTHROPIC_API_KEY`) — Claude Haiku writes a short first-person synthesis tying the cards together; it only ever rephrases the deterministic facts (never invents a number), and every card renders fine without it

**Workout of the Day**
- Rule-based session-type engine — targets a weekly mix (steady-state, interval, threshold, long/test) against your last 7 days, modified by a CAWR training-load signal
- Target pace calculated from your 2k PB with zone offsets
- Warm-up, main set, cool-down, and coaching notes generated daily
- Training-load transparency — today's CAWR value is shown on the WOD card whenever it swaps in an easier or harder session for you, so the "why" is never hidden
- Optional AI-assisted coaching narrative (`USE_AI_WOD=true` + `ANTHROPIC_API_KEY`) — Claude Haiku writes the warm-up/cool-down/coaching text for each WOD, tailored to your recent training load; the structured workout itself stays rule-based, and it falls back to the static text automatically if the API is unavailable
- Random WOD generator — choose intensity, effort level, and workout type; your free-text notes are passed to the AI coach when enabled
- 27 distinct workout templates
- WOD history calendar — browse past months day by day, colour-coded for pending vs. completed, click any day for the full workout detail
- Actual-vs-planned feedback — marking a WOD complete auto-links the one workout you synced that day (when it's unambiguous) and shows whether you hit target pace within 2%

**Gamification**
- 17 badges across Performance, Volume, Consistency, and Efficiency categories — the four
  lifetime-metres badges show an ETA projected from your current 28-day pace while locked
- Season challenges — quarterly distance, PB attempts, consistency, monthly volume
- Challenge History — whether past quarters and months hit their targets, since the live challenges only ever show the current one
- Custom Goals — every other target in the app is fixed; set your own distance-by-deadline or PB-pace target, with live progress and (for distance goals) a projected ETA
- You vs. Past You — compare this month against last month, 3 months ago, and 12 months ago
- Stale PB nudges on the Achievements hub — shown for PBs 90 days to a year old; beyond a year
  it's a quiet note on the PBs page instead of an ongoing nudge
- Notifications when you earn a badge, cross a lifetime-metres milestone, or complete a virtual journey — email by default, with optional ntfy.sh, Discord, and generic-webhook channels you can enable independently (`.env`, no UI)
- Optional weekly training digest (`NOTIFY_WEEKLY_DIGEST=true`) — a Sunday-evening summary of metres and sessions that week, any PB, and the soonest-projected still-locked badge, off by default since it's a recurring email rather than an achievement ping

**Virtual Journeys**
- Row the world's great routes — metres rowed move you along the route in real time
- Real maps (Leaflet.js + OpenStreetMap) — every waypoint plots at its real-world coordinates, with a smoothed route line through them and your current position as a pulsing marker
- The Boat Race · 6.8 km · 6 waypoints
- Length of Windermere · 18 km · 5 waypoints
- English Channel · 34 km · 3 waypoints
- Loch Ness · 37 km · 5 waypoints
- The Marathon · 42.195 km · 6 waypoints
- London to Brighton · 87 km · 6 waypoints
- Hadrian's Wall · 135 km · 6 waypoints
- The Thames Path · 294 km · 9 waypoints
- Camino de Santiago · 780 km · 9 waypoints
- Land's End to John o'Groats · 1,407 km · 9 waypoints
- Row the Atlantic · 4,800 km · 5 waypoints
- Trans-Siberian Railway · 9,289 km · 11 waypoints
- Cape to Cairo · 10,200 km · 11 waypoints
- Around the World · 40,075 km · 12 waypoints
- To the Moon · 384,400 km · 8 waypoints
- Waypoint ETAs based on 28-day rolling average pace
- Click any waypoint (map or list) for a popup with details and a Wikipedia link
- Multiple journeys can run simultaneously

**Other**
- "Last synced" indicator on the Dashboard, and a notification (email and/or ntfy/Discord/webhook,
  same channels as above) if a nightly sync, PB recalc, badge evaluation, or backup job fails —
  so a broken sync doesn't sit unnoticed
- Nightly automated database backup (30-day retention), written to `data/backups/`
- One-click restore from any backup on the Export Data page — a type-to-confirm dialog guards
  against accidental clicks, and restoring first snapshots your current data so the restore
  itself is undoable
- Download any backup file directly for offsite storage, no SSH needed
- Dark mode default with light mode toggle (persisted)
- Fully responsive — iPhone and iPad optimised with hamburger nav drawer
- Installable as a home-screen app (PWA) — manifest, app icon, and a service worker that caches static assets for a faster reload
- Optional in-app feedback form (needs `FEEDBACK_EMAIL`)
- FAQ and Quick Start guide included

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.13 · Flask · SQLAlchemy · Flask-WTF (CSRF) · Gunicorn |
| Database | SQLite (single file, Docker volume) |
| Scheduler | APScheduler (embedded, nightly sync) |
| Frontend | Jinja2 · Vanilla JS · Chart.js |
| Container | Docker · Docker Compose |
| Email | Flask-Mail · Gmail SMTP |
| Data source | Concept2 Logbook API |

---

## Self-Hosting

### Prerequisites

- Docker and Docker Compose — on Mac or Windows, the easiest way to get both is [Docker Desktop](https://www.docker.com/products/docker-desktop/), which bundles Compose automatically. On Windows, Docker Desktop requires WSL2, which its installer will prompt you to enable if it isn't already. On Linux, install [Docker Engine](https://docs.docker.com/engine/install/) directly (Compose is included as the `docker compose` plugin in current versions).
- A Concept2 Logbook account with workout history
- A Concept2 API token (the Setup page explains where to get it), or just a CSV export from your logbook
- Optional: a Gmail account with an app password (for email notifications and the feedback form)

### Setup (about five minutes)

You need two things: Docker, and a Concept2 token (the Setup page tells you how to get one).
No cloning, no editing config files.

**1. Make a folder and a `docker-compose.yml` in it**

```yaml
services:
  ergbook:
    image: ghcr.io/psalsbury/ergbook:latest
    container_name: ergbook
    ports:
      - "127.0.0.1:7376:7376"
    environment:
      - TZ=Europe/London          # your own time zone, so the nightly sync runs at your 3am
    volumes:
      - ./data:/app/data
      - ./csv-data:/app/csv-data:ro
    restart: unless-stopped
```

Use an [IANA time zone name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) for
`TZ`, for example `America/New_York`. Without it the container runs on UTC.

**2. Start it**

```bash
docker compose up -d
```

**3. Open <http://localhost:7376> and follow the welcome banner to Setup**

Paste your Concept2 token, press **Test and save**, and Ergbook downloads your whole history in the
background. Optionally add your maximum heart rate and weight on the same page.

Every tagged release is published as a multi-arch image (`linux/amd64` and `linux/arm64`, so it
runs on Raspberry Pi and other ARM boards). Pin a version instead of `latest` if you prefer; see the
[Releases page](https://github.com/psalsbury/ergBook/releases).

**Optional: a `.env` file.** Anything on the Setup page can instead go in a `.env` file beside the
compose file (add `env_file: .env` to the service), which also unlocks the extras: `APP_PASSWORD`,
`SYNC_HOUR`, `BACKUP_COPY_DIR`, email notifications and more. See `.env.example` for the full list.
Values in `.env` win over the Setup page.

> **⚠️ No built-in authentication — keep it on a trusted network.** Ergbook has no login: anyone who
> can reach the port can view, change, export and restore your data. The compose file therefore publishes
> it on `127.0.0.1` only (this computer). To open it to your phone or other devices, change the port line
> to `"7376:7376"` — but only on a home network you trust, never forwarded from your router or exposed to
> the internet. For remote access, use a VPN such as Tailscale, or a reverse proxy that adds its own login.

### Building from source instead

Want to run unreleased changes, or contribute? Clone the repo and build locally instead of
pulling the image:

```bash
git clone https://github.com/psalsbury/ergBook.git
cd ergBook
cp .env.example .env   # then edit it as in step 2 above
```

The repo's `docker-compose.yml` already uses `build: .` in place of the `image:` line above —
nothing to change there. Then:

```bash
docker compose up -d --build
```

Everything else (`.env`, volumes, ports) is identical either way.

---

## AI-Assisted Coaching (Optional)

Everything in Ergbook works fully offline with `USE_AI_WOD=false` (the default) — the WOD engine is entirely rule-based and never makes an external call. If you opt in by setting `USE_AI_WOD=true` and supplying your own `ANTHROPIC_API_KEY`:

- Ergbook sends a small amount of workout context (workout type, target pace, recent training load, and any notes you typed into the Random WOD Generator) directly to the Anthropic API, using the key you provided.
- Anthropic's response — just the coaching text — is used to replace the warm-up/cool-down/coaching notes for that WOD. No other data (your name, account, history, or PBs beyond what's needed for that one prompt) is sent.
- Leave `ANTHROPIC_API_KEY` blank (the default) and this feature is completely inert.

The **Insights** page has the same optional AI layer, gated separately by `USE_AI_INSIGHTS=true` (also off by default). When enabled, Ergbook sends only the already-computed insight facts (the patterns and their numbers — no raw workout history) to Anthropic, and gets back a short coaching paragraph that rephrases them. The insight cards themselves are computed entirely on your server and show with or without the API key.

Everything else — sync, PBs, badges, charts — is between your server and the Concept2 API only. Virtual Journeys are a partial exception: the route maps fetch tile images live from OpenStreetMap on every view (no offline cache, unlike the rest of the app), and clicking a waypoint sends its name to Wikipedia's API to fetch a summary and photo. Neither sends any of your workout data — just place names and map viewport coordinates, the same as any other web map.

---

## Feedback

The feedback form is **off by default**. Set `FEEDBACK_EMAIL=you@example.com` in `.env` (with your SMTP settings) and a Feedback button appears that emails the message to that address. Nothing else is sent: the category, an optional name, the message and the page you were on.

Badge, milestone and journey notifications go to `NOTIFY_EMAIL` (your own inbox by default). If you set `NOTIFY_NTFY_TOPIC`, `NOTIFY_DISCORD_WEBHOOK_URL` or `NOTIFY_WEBHOOK_URL`, the same text is also sent to that third-party service.

## Project Structure

```
ergbook/
├── app.py                  # Flask app factory
├── models.py               # SQLAlchemy models
├── c2_api.py               # Concept2 API client
├── pb_engine.py            # Personal best calculation
├── badge_engine.py         # Badge evaluation
├── wod_engine.py           # WOD generation
├── ai_coach.py             # Optional AI coaching narrative for WODs (USE_AI_WOD)
├── insights_engine.py      # Deterministic pattern-spotting rules for the Insights page
├── insights_ai.py          # Optional AI "coach's read" synthesis (USE_AI_INSIGHTS)
├── scheduler.py            # APScheduler jobs: nightly sync, PB recalc, badges, backup
├── backup.py               # Nightly SQLite backup with retention pruning
├── notify.py               # Notifications (email/ntfy/Discord/webhook): badges, milestones, journey completions
├── blueprints/
│   ├── tracker.py          # Core routes and HR zone filters
│   ├── wod.py              # Workout of the Day routes
│   ├── gamification.py     # Badges, challenges, journeys
│   └── feedback.py         # Feedback form
├── templates/              # Jinja2 HTML templates
├── static/                 # CSS, JS, PWA manifest and icons
├── data/                   # SQLite database + nightly backups (Docker volume)
├── .env.example            # Environment variable template
├── VERSION                 # Current SemVer, read by app.py at startup
├── CHANGELOG.md            # Release history
├── docker-compose.yml
└── Dockerfile
```

---

## Roadmap

- [ ] Force-curve / drive-recovery-time visualisation per stroke (basic pace & stroke-rate-over-time chart already shipped) — **note:** likely blocked by data availability; Concept2's Logbook API only exposes per-stroke time/distance/pace/rate/heart-rate, no force-curve data (that's PM5-local, not in the cloud API this app talks to)

---

## Contributing

Bug reports, small fixes, and doc corrections are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for how to get set up and what's most useful.

---

## License

MIT License — free to use, modify, and distribute with attribution.

Copyright (c) 2026 dsubtle1 (Row Tracker, the project this was forked from)  
Copyright (c) 2026 psalsbury (Ergbook changes)

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

---

*Built for a Concept2 RowErg. Tested on a Proxmox homelab with Docker and Portainer.*
