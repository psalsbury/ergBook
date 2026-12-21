# Ergbook — Quick Start Guide

*Alpha release · v0.9.0*

---

You've completed the installation and Ergbook is running at `http://localhost:7376`. This guide walks you through everything to do next.

---

## Step 1 — Sync Your Workouts

On the Dashboard, click the **Sync Workouts** button.

Ergbook will connect to your Concept2 Logbook and pull in your full workout history. Depending on how many workouts you have, this may take up to a minute. You'll see a message when it's done showing how many workouts were imported.

> After the first sync, Ergbook syncs automatically every night (3:00 AM unless you set `SYNC_HOUR`). You can always click Sync manually to pull in your latest session straight away.

If you have older seasons your Concept2 account didn't have API access for, click **Import CSV** next to the Sync button to upload a season export from the Concept2 Online Logbook instead. The results table shows exactly how many rows were inserted, filtered as non-RowErg, already imported, or genuinely invalid (a missing/malformed Log ID or Date) — so a real parsing problem never hides inside ordinary filtering.

---

## Step 2 — Explore the Dashboard

Once synced, your Dashboard shows:

- **Lifetime metres** — your total rowing distance with a circular gauge toward the next milestone
- **Current streak** — consecutive days with at least one workout
- **This week / this month** — workout counts for the current periods
- **Last session** — distance, pace, and date of your most recent row
- **Pace trend & weekly volume** — mini sparkline previews of your recent training
- **Your Progress** — a checklist of every active or completed virtual journey
- **Journey Map** — a small map preview of whichever active journey you're furthest along on, with a link to its full route page
- **52-week heatmap** — a full year of training volume at a glance; click any square to see that day's individual workouts, with a link through to that day's full Day View

---

## Step 3 — Check Your Personal Bests

Click **PBs** in the navigation bar.

Ergbook automatically calculates your best times and distances across 8 standard categories:

- Distance pieces: 100m, 500m, 1,000m, 2,000m, 5,000m, 10,000m
- Time pieces: 30 minutes, 60 minutes

PBs are recalculated after every sync. If a PB is more than 90 days old, you'll see a nudge to go test it again.

Below your PBs, a **Best Splits** table shows your all-time top 10 fastest single splits by /500m pace, pulled from any interval workout with per-split data. Splits aren't recorded for CSV-imported history, so if you imported past seasons the page tells you how many workouts that excludes rather than just leaving them out quietly.

---

## Step 4 — Look at Your Charts

Click **Charts** in the navigation bar to explore three views:

- **Pace Trend** — your 500m pace over time with a 10-session rolling average
- **Efficiency** — pace vs. stroke rate to see how your technique is evolving
- **Training Load** — your acute vs. chronic workload ratio (CAWR) to track training stress over time

---

## Step 5 — Get Today's Workout

Click **WOD** in the navigation bar.

Ergbook generates a daily Workout of the Day based on your recent training. Pace targets are set automatically from your 2k personal best.

If your training load (CAWR, see Step 4) is unusually high or low, the WOD card shows a short note explaining why today's session was nudged easier or toward quality work.

If today's WOD doesn't suit you, you can:
- Click **Force Regenerate** for a new one
- Browse the **WOD Library** and assign any workout manually
- Use the **Random WOD Generator** to build your own by choosing intensity, effort level, and type

Click **View all →** under History to open the WOD calendar — a month-by-month grid of every past WOD, colour-coded for pending vs. completed. Click any day to see its workout detail, or use Prev/Next to browse other months.

> Want Claude to write your warm-up, cool-down, and coaching notes instead of the built-in text? Set `USE_AI_WOD=true` and add an `ANTHROPIC_API_KEY` in your `.env`. The workout structure stays rule-based either way — this only changes the coaching text, and quietly falls back to the static version if it's off or unavailable.

---

## Step 6 — Start a Virtual Journey

Click **Journeys** in the navigation bar.

Pick one of fifteen virtual journeys, from short quick wins (the Boat Race course, Windermere, the Marathon) to epics like Around the World and the Moon, and click **Start**. Every metre you row from that point counts toward your progress, shown with an animated scene and, where there is one, a real map:

- 🚣 **The Boat Race** — Putney to Mortlake, the University Boat Race course, 6.8 km, 6 waypoints
- 🏞️ **Length of Windermere** — Lakeside to Ambleside, England's longest lake, 18 km, 5 waypoints
- ⛴️ **English Channel** — Dover, England to Cap Gris-Nez, France, 34 km, 3 waypoints
- 🦕 **Loch Ness** — Fort Augustus to Dores, the whole loch, 37 km, 5 waypoints
- 🏃 **The Marathon** — Greenwich to The Mall, 26.2 miles, 42.195 km, 6 waypoints
- 🚴 **London to Brighton** — Big Ben to Brighton Pier, the classic bike ride, 87 km, 6 waypoints
- 🧱 **Hadrian's Wall** — Wallsend to Bowness-on-Solway, coast to coast, 135 km, 6 waypoints
- 🌳 **The Thames Path** — The source to the Thames Barrier, 294 km, 9 waypoints
- 🐚 **Camino de Santiago** — St-Jean-Pied-de-Port to Santiago de Compostela, 780 km, 9 waypoints
- 🥾 **Land's End to John o'Groats** — The length of Great Britain, 1,407 km, 9 waypoints
- 🌊 **Row the Atlantic** — La Gomera, Canary Islands to Antigua, 4,800 km, 5 waypoints
- 🚂 **Trans-Siberian Railway** — Moscow to Vladivostok, 9,289 km, 11 waypoints
- 🦁 **Cape to Cairo** — Cape Town to Cairo, the length of Africa, 10,200 km, 11 waypoints
- 🌍 **Around the World** — All the way round the equator, 40,075 km, 12 waypoints
- 🌕 **To the Moon** — Earth to the Moon, 384,400 km, 8 waypoints

You can run as many as you like simultaneously. Each shows your current position, upcoming waypoints, and an estimated arrival date based on your recent training pace. Click any waypoint — on the map or in the list — for a popup with more detail and a link to look it up on Wikipedia.

---

## Step 7 — Check Your Achievements

Click **Achievements** in the navigation bar to see:

- **Badges** — 17 badges across Performance, Volume, Consistency, and Efficiency categories, awarded automatically as you hit milestones
- **Season Challenges** — quarterly targets including distance goals, PB attempts, and consistency streaks, plus a **Challenge History** section showing whether past quarters and months hit their targets
- **Custom Goals** — every other target in the app is fixed; set your own distance-by-deadline or PB-pace target, with live progress and (for distance goals) a projected ETA
- **You vs. Past You** — a side-by-side comparison of your training across this month, last month, 3 months ago, and 12 months ago

> You'll also get notified whenever you earn a badge, cross a lifetime-metres milestone, or finish a virtual journey — email by default (`NOTIFY_EMAIL` in your `.env`, defaults to your own `MAIL_USERNAME` inbox if left blank), or ntfy/Discord/a generic webhook if you set `NOTIFY_NTFY_TOPIC`, `NOTIFY_DISCORD_WEBHOOK_URL`, or `NOTIFY_WEBHOOK_URL` instead or in addition. A weekly training-digest email (metres/sessions, any PB, next badge ETA) is also available but off by default — set `NOTIFY_WEEKLY_DIGEST=true` to turn it on.

---

## Step 8 — See Your Insights

Click **Insights** in the navigation bar. Ergbook reads your whole history and surfaces patterns in plain language — which day you row fastest, whether a rest day sharpens your next session, how your pace is trending, which stroke rate your steady pieces fly at, and more. Each pattern shows as a card, tagged **Strong pattern** or **Early signal** so you know how much to trust it, and the strongest ones suggest a next step.

Don't worry if the page looks sparse at first — insights only appear once there's enough data behind them to trust, so more cards unlock as you log sessions.

> Want a short "coach's read" that ties the cards together in a sentence or two? Set `USE_AI_INSIGHTS=true` and add an `ANTHROPIC_API_KEY` in your `.env`. It only ever rephrases the numbers already on the page, and the cards work exactly the same without it.

---

## A Few Tips

- **Dark/light mode** — use the ☀️ toggle in the top-right corner to switch themes
- **Install as an app** — on iPhone/iPad, tap Share → Add to Home Screen in Safari for a full-screen, icon-launched app. On Android/Chrome, use the browser's Install app option (needs HTTPS to appear — see the FAQ)
- **Heatmap drill-down** — click any square in the 52-week heatmap to see that day's individual workouts in detail
- **Day View** — every date has a unified page (linked from the heatmap, the WOD history calendar, and any workout detail page) showing that day's planned WOD, actual workout(s), the actual-vs-planned comparison, notes, and any PB achieved, all in one place
- **Keeping your app running** — if you want Ergbook to run in the background without keeping a terminal window open, use `docker compose up -d` instead of `docker compose up`. See the Installation Guide for details.
- **Your data** — all workout data is stored in `ergbook/data/row_tracker.db`. It's backed up automatically every night to `row-tracker/data/backups/`, keeping the last 30 days — worth copying that folder somewhere off the server occasionally too. Want just your workouts or PBs as a CSV or JSON file? Use **Export Data** next to the Sync button on the Dashboard. Need to roll back? The same Export Data page lists every nightly backup with a one-click Restore button (type-to-confirm, since it replaces all current data — your pre-restore data is saved automatically first) and a Download button to save that snapshot file directly, no SSH needed.

---

## Sending Feedback

This is an alpha release and your input matters. Click the **💬 Feedback** button in the navigation bar on any page to report a bug, suggest a feature, or ask a question.

For a list of known issues and common questions, click **FAQ** in the navigation bar.

---

*Last updated: August 7, 2026*
