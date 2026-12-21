# Ergbook — FAQ & Known Issues

*Alpha release · v0.9.0*

---

## Frequently Asked Questions

### Getting Started

**What is Ergbook?**
Ergbook is a personal analytics app for Concept2 rowing machine workouts. It connects to your Concept2 Online Logbook and pulls your workout data automatically, giving you pace trends, personal bests, badges, virtual journeys, and daily workout recommendations — all in one place.

**Do I need a Concept2 account?**
Yes. Ergbook pulls your data from the Concept2 Online Logbook. If you row with a Concept2 machine and use the ErgData app, your workouts are already being synced to your logbook automatically after each session.

**How does Ergbook get my workout data?**
It connects to the Concept2 Logbook API using your account credentials. Once connected, it syncs your workouts automatically every night at 3:00 AM by default (set `SYNC_HOUR` in `.env` to change it; the time follows your `TZ` setting) and you can also trigger a manual sync at any time from the Dashboard.

**Does it work on my phone or tablet?**
Yes — Ergbook is fully responsive and optimised for iPhone and iPad, with a hamburger nav drawer on smaller screens.

**Can I install Ergbook like an app on my phone?**
Yes. On iPhone/iPad, open Ergbook in Safari, tap the Share icon, then **Add to Home Screen** — it launches full-screen with its own icon, no browser chrome. On Android/Chrome, look for an **Install app** option in the browser menu. Full install support (the browser-native install prompt) requires the app to be served over HTTPS — on a plain-HTTP homelab setup, iOS's Add to Home Screen still works, but Android's install prompt may not appear until you put a reverse proxy with a certificate in front of it.

**Is Ergbook secure? Does it have a login?**
No — there is no built-in authentication. Anyone who can reach the app's port can view, edit, export and restore your data, so keep it on a network you trust. The default `docker-compose.yml` publishes it on `127.0.0.1` only (the computer running it); to reach it from your phone, change the port line to `"7376:7376"` on a trusted home network. Don't port-forward it from your router or expose it to the internet — for remote access use a VPN such as Tailscale, or put a reverse proxy with its own login in front of it.

---

### Data & Sync

**How often does my data sync?**
Automatically every night at 3:00 AM by default. Set `SYNC_HOUR` (and `SYNC_MINUTE`) in your `.env` to change it; the time follows `TZ` in the same file, which defaults to UTC. You can also click the Sync button on the Dashboard at any time to pull in your latest workouts immediately.

**How do I know if the nightly sync is actually working?**
The Dashboard shows a "Last synced" indicator next to the Sync button, so you don't have to take it on faith. If a nightly sync, PB recalc, badge evaluation, or backup job fails, Ergbook also sends a notification through whichever channels you've configured (email, ntfy, Discord, webhook — see the notifications question above), so a broken sync doesn't go unnoticed.

**My latest workout isn't showing — what should I do?**
First, make sure your workout has synced to the Concept2 Online Logbook via ErgData. Then click the Sync button on the Dashboard. If it still doesn't appear, wait a few minutes and try again — occasionally the Concept2 API has a short delay.

**I also own a SkiErg or BikeErg — will those show up?**
No — Ergbook only pulls RowErg results by design; SkiErg/BikeErg support isn't currently on the roadmap. If your Concept2 account has non-rower results logged, sync now checks for that and logs a warning (visible via `docker logs`) rather than silently dropping them with no trace, so it's diagnosable if it ever matters to you.

**Can I import workouts from a CSV or other file?**
Yes — for seasons your Concept2 account didn't have API access for yet, export a season CSV from the Concept2 Online Logbook and upload it on the Import CSV page (linked from the Dashboard). The results table breaks skipped rows into three separate counts — not RowErg (e.g. BikeErg/SkiErg, filtered by design), already imported, and invalid (a missing or malformed Log ID or Date) — with a warning if any row is genuinely invalid, so a real parsing problem can't hide inside ordinary filtering.

**Will my historical workouts appear?**
Yes. The first time Ergbook syncs, it backfills your full workout history from the Concept2 Logbook.

**Is my data backed up?**
Yes — every night at 3:30 AM (right after sync, PB recalculation, and badge evaluation), Ergbook copies the database to `data/backups/`, keeping the last 30 days. It's still worth copying that folder to another disk or machine occasionally in case the whole server goes down.

**Can I restore from a backup myself?**
Yes — the Export Data page lists every backup with a Restore button next to it. Restoring requires typing RESTORE into a confirmation dialog first, since it's destructive: it replaces all current data with the chosen snapshot. Your current data is automatically saved as its own timestamped safety copy right before the swap, so a restore is itself undoable — just restore that safety copy if you change your mind. No SSH or terminal access needed.

**Can I get a backup file off the server without SSH?**
Yes — each row in the Export Data page's backup list also has a Download button that saves that snapshot's `.db` file directly, for offsite storage on your own machine.

**Why are the files in my data folder owned by a different user?**
Since v0.34.0 the container runs as an unprivileged `app` user (uid 999) instead of root, and on startup it hands the `data/` folder to that user so it can keep writing the database and backups. On a Linux host you'll see those files owned by uid 999. Reading or copying them from the host as root (or with `sudo`) works as before; to edit them as your own user, use `sudo` or add yourself to a group that can read them.

**Can I export my data?**
Yes — click **Export Data** next to the Sync button on the Dashboard. You can download your full workout history or personal bests as CSV (for spreadsheets) or JSON (for other tools), separately from the automatic nightly backup.

**Can I filter or search my workout list?**
Yes — the Workouts page has a filter bar for date range and distance range (e.g. every 10k+ session in a given month). Filters combine, carry across pages, and can be bookmarked or shared since they're plain URL parameters — clear them with the Clear button or by revisiting the page with no filters.

**Can I add a note to a workout?**
Yes — every workout detail page has a Notes field near the top. Free text, up to 2,000 characters, saved with its own button. Good for things Concept2 doesn't track: how you felt, equipment changes, why a session got cut short.

**Can I delete a workout?**
Yes — open the workout and click Delete workout at the top right of the stats. Use it when a sync brought in a duplicate or wrong data. Personal bests and badges are recalculated from what's left, and the workout is remembered as deleted so a later sync or CSV import won't bring it back. Deletion can't be undone from the app (restore a backup if you need it back).

**Can I compare two workouts side by side?**
Yes — tick the checkbox next to any two workouts on the Workouts page and click Compare. You'll get a split-by-split pace chart overlaying both, plus a table of every split from each. This needs per-split detail from Concept2, so it won't work for a single continuous piece with no intervals, or a CSV-imported workout (no split data comes with a CSV import).

**Is there one page that shows everything that happened on a given day?**
Yes — the Day View. Click any date in the dashboard heatmap or the WOD history calendar, or "View full day" on any workout detail page, and you'll get that day's planned WOD, every workout actually synced, the actual-vs-planned comparison (if the two are linked), your notes, and any personal best achieved — all in one place, with prev/next navigation to browse adjacent days.

**My lifetime metres don't match the Concept2 website — why?**
If you do interval workouts, Concept2 tracks the light rowing between intervals as separate "rest" meters, apart from each interval's own distance. Ergbook includes those rest meters in lifetime and volume totals (the Dashboard total, volume badges, virtual journeys, and Season Challenges) — matching what Concept2's own site counts — but never in pace, personal bests, or single-piece test results, which stay based on work-interval meters only so a slower recovery split can't inflate your times. A small remaining gap usually means a manually-entered starting/legacy total on your Concept2 profile that predates connected-device logging, since that number isn't exposed by Concept2's results API at all.

---

### Personal Bests

**How are personal bests calculated?**
PBs are recalculated automatically after every sync across 8 categories: 100m, 500m, 1000m, 2000m, 5000m, 10000m, 30 minutes, and 60 minutes. The app scans your full workout history each time.

**What does the "stale PB" warning mean?**
If a personal best hasn't been improved in 90 or more days, Ergbook flags it as stale and shows a nudge on the Achievements hub. It's a reminder to test that category again.

**Can I see how a PB improved over time, not just the current best?**
Yes — click **View progression** on any PB card to open a chart of every genuine record-breaking result in that category, in order, not just the current-vs-previous comparison shown on the card itself. Categories with fewer than two recorded improvements show a "not enough data yet" message instead of an empty chart.

---

### Workout of the Day

**How is the daily WOD generated?**
The engine picks a session type each day from two signals, not a long-term training phase: it looks at what's under-represented in your last 7 days against a target mix (2 steady-state, 1 interval, 1 threshold, 1 long/test piece per week, test pieces capped to once every 14 days), then applies a CAWR (acute:chronic training load) modifier on top — forcing an easy steady-state session when your load is elevated, and biasing toward interval or threshold work when it's low. Pace targets are based on your 2k personal best.

**Can I get a different WOD if I don't like today's?**
Yes — click Force Regenerate on the WOD page to get a new one. You can also browse the full WOD library and assign any workout manually.

**What is the Random WOD Generator?**
It lets you generate a one-off workout by specifying intensity (light / medium / heavy), effort level (low / medium / high), and type (steady state / intervals / threshold / surprise me). You can also add optional notes like "tired legs today."

**What does the WOD History calendar show?**
Click View all under History on the WOD page to open a month-by-month calendar of every day a WOD was generated. Days are colour-coded for pending vs. completed, and clicking any day opens its workout title, target pace, zone, and status. Use Prev/Next to browse other months, including previous years.

**When I mark a WOD complete, does it check how I actually did?**
When it can. Clicking Mark Complete automatically links the workout you synced that day — but only when there's exactly one candidate for that date, since guessing between two same-day sessions would risk linking the wrong one. Once linked, the WOD card shows whether you hit target pace within 2%, or how far off you were. If sync hasn't picked up that day's workout yet, or more than one workout landed on the same date, no automatic comparison appears — same rule-based logic behind it either way, just nothing to compare against yet.

**Why does my WOD sometimes say "training load elevated" or "training load is low"?**
The engine tracks your CAWR (acute:chronic workload ratio — your last 7 days of volume vs. your last 42 days) and quietly uses it to steer today's session: a high ratio forces an easy steady-state day so you can recover, a low ratio biases toward interval or threshold work to rebuild fitness. The note on the WOD card just makes that visible — same logic as always, it used to happen with no explanation. It only appears once you have 42+ days of workout history for the ratio to be computed.

**Can Claude write my coaching notes?**
Optionally. Set `USE_AI_WOD=true` and add an `ANTHROPIC_API_KEY` in your `.env` and Claude Haiku will write the warm-up, cool-down, and coaching notes for each WOD, tailored to your recent training load, effort request, or any notes you type into the Random WOD Generator. The workout structure itself (intervals, pace targets) is always rule-based and unaffected. If the API key isn't set, or the request fails for any reason, Ergbook silently falls back to the built-in static coaching text — this feature is off by default and never blocks WOD generation.

---

### Insights

**What is the Insights page?**
It reads your whole workout history and surfaces patterns in plain language — things like which day you tend to row fastest, whether a rest day sharpens your next session, how your pace is trending, which stroke rate your steady pieces fly at, and how this year compares to last. It also closes with a Milestones section of all-time highlights (years rowing, biggest single day, total hours on the erg, total workouts logged, total calories burned, total strokes taken, peak heart rate, longest streak). Each card may carry a suggested next step.

**Why don't I see many insights yet?**
Every insight has to clear a minimum-sample and significance check before it appears — a pattern won't show up on three data points. Cards are tagged **Strong pattern** or **Early signal** so you can tell how much weight to give each one. If you're under 60 logged workouts, a banner at the top shows your progress toward that floor.

**Why does a section say "Checked — no pattern found" instead of just being empty?**
A couple of checks (day-of-week, rest-day effect) can fail for two different reasons, and the page is honest about which one happened: either there isn't enough data yet, or there's enough data and the pattern simply isn't there for you right now — your pace genuinely doesn't vary by weekday, say. The second case gets a plain "checked, nothing found" note instead of a countdown, since more workouts logged won't necessarily change that outcome. It's not a bug or a bare page — it's the engine telling you it looked and found nothing to report.

**Are the insights AI-generated?**
No — the cards are computed entirely on your own server by a rule-based engine, and work fully offline. There's an *optional* extra: set `USE_AI_INSIGHTS=true` with an `ANTHROPIC_API_KEY` and Claude Haiku adds a short first-person "coach's read" at the top that ties the cards together. It only ever rephrases the numbers the engine already computed — it never invents a figure — and everything works the same without it.

---

### Achievements & Badges

**How do I earn badges?**
Badges are awarded automatically after each sync when the conditions are met. There are 17 badges across four categories: Performance, Volume, Consistency, and Efficiency. Once earned, a badge is yours permanently.

**Why hasn't my badge been awarded yet?**
Badge evaluation runs after each sync. Try triggering a manual sync from the Dashboard. If the conditions have been met and the badge still hasn't appeared, use the Feedback button to let us know.

**Why do some locked badges show a progress bar and others just say "Locked"?**
Badges with a single clear numeric target (lifetime metres, best single-session distance, streak length, or best 7-day workout count) show a progress bar toward that target. Badges based on a one-off condition (like a specific pace threshold or a PB improvement) don't reduce to a meaningful percentage, so they stay a plain "Locked" until earned.

**What's the ETA shown on some locked badges?**
The four lifetime-metres badges (First 100k, Quarter Million, Half Million, One Million) project a rough unlock date from your rolling 28-day average pace — the same calculation the virtual journeys use for their waypoint ETAs. It disappears if your recent pace is flat (no data to project from) and updates as your pace changes, so treat it as a rough "at this rate" estimate, not a promise.

**What are Season Challenges?**
Quarterly targets that reset on January 1, April 1, July 1, and October 1. They include a distance target, a PB season checklist, a consistency challenge, and a monthly volume goal.

**What happened to last quarter's challenge — did I hit it?**
Check Challenge History, below the live challenges on the Season Challenges page. It shows the last 4 quarters and last 6 months with a hit/miss result for the quarterly distance and monthly volume targets, so hitting (or missing) a target doesn't just vanish once the period rolls over.

**Can I set my own goals instead of the built-in targets?**
Yes — every target elsewhere in the app (200,000m/quarter, 80,000m/month, badge thresholds) is fixed. Custom Goals (linked from the Achievements hub) lets you set your own: a distance target by an optional deadline (metres are counted from when you create the goal, not your lifetime total), or a PB-pace target for one of the 8 standard categories (e.g. "break 7:00 for 2k"). Distance goals get a projected ETA from your rolling 28-day pace, same as the lifetime-metres badges; PB-pace goals don't, since pace improvement doesn't extrapolate the same way cumulative distance does.

**Will I get notified when I earn a badge, hit a milestone, or finish a journey?**
Yes — Ergbook notifies you automatically after every sync that earns a new badge, crosses a lifetime-metres milestone (100k, 250k, 500k, 1M, and so on), or completes a virtual journey. By default that's email: it reuses the same Flask-Mail setup as the feedback form, but sends to `NOTIFY_EMAIL` in your `.env` (defaults to `MAIL_USERNAME` — your own inbox — if left blank) rather than the feedback address.

**Can I get notifications somewhere other than email?**
Yes — set any of `NOTIFY_NTFY_TOPIC`, `NOTIFY_DISCORD_WEBHOOK_URL`, or `NOTIFY_WEBHOOK_URL` in your `.env` and Ergbook sends the same notifications there too (ntfy.sh, a Discord channel, or any endpoint that accepts a JSON POST). All four channels are independent — enable any combination, including none of them plus email, or drop email entirely by leaving `NOTIFY_EMAIL`/`MAIL_USERNAME` blank. Each channel fails independently, so a broken webhook never blocks the others. There's no in-app settings page for this — it's `.env`-only, like the Concept2 and mail integrations.

**Is there a weekly summary email?**
Optional, and off by default — set `NOTIFY_WEEKLY_DIGEST=true` in your `.env`. Unlike the badge/milestone/journey notifications above, which only fire on an achievement, this sends every Sunday evening regardless of activity: metres and sessions that week, any PB, and the soonest-projected still-locked badge. Uses the same channels configured above.

---

### Virtual Journeys

**What are the virtual journeys?**
Fifteen independent routes, from a 6.8 km rowing quick-win to the Moon, so there is something for every total. Metres count from the day you start, and each journey has its own animated scene showing your progress (boat, bike, train, jeep, plane or rocket). Short ones come first; any route with a map is plotted on a real map (Leaflet + OpenStreetMap) with every waypoint at its real-world coordinates:
- **The Boat Race** — Putney to Mortlake, the University Boat Race course, 6.8 km, 6 waypoints
- **Length of Windermere** — Lakeside to Ambleside, England's longest lake, 18 km, 5 waypoints
- **English Channel** — Dover, England to Cap Gris-Nez, France, 34 km, 3 waypoints
- **Loch Ness** — Fort Augustus to Dores, the whole loch, 37 km, 5 waypoints
- **The Marathon** — Greenwich to The Mall, 26.2 miles, 42.195 km, 6 waypoints
- **London to Brighton** — Big Ben to Brighton Pier, the classic bike ride, 87 km, 6 waypoints
- **Hadrian's Wall** — Wallsend to Bowness-on-Solway, coast to coast, 135 km, 6 waypoints
- **The Thames Path** — The source to the Thames Barrier, 294 km, 9 waypoints
- **Camino de Santiago** — St-Jean-Pied-de-Port to Santiago de Compostela, 780 km, 9 waypoints
- **Land's End to John o'Groats** — The length of Great Britain, 1,407 km, 9 waypoints
- **Row the Atlantic** — La Gomera, Canary Islands to Antigua, 4,800 km, 5 waypoints
- **Trans-Siberian Railway** — Moscow to Vladivostok, 9,289 km, 11 waypoints
- **Cape to Cairo** — Cape Town to Cairo, the length of Africa, 10,200 km, 11 waypoints
- **Around the World** — All the way round the equator, 40,075 km, 12 waypoints
- **To the Moon** — Earth to the Moon, 384,400 km, 8 waypoints

**Does the journey map need an internet connection?**
Yes, for the map tiles specifically — they're fetched live from OpenStreetMap on every view, unlike the rest of the app, which works fully offline. If tiles can't load (no network, air-gapped homelab), the map area will just appear blank; your progress, stats, and the waypoint list below it are unaffected either way, since those come from your own server.

**How do I start a journey?**
Go to Journeys in the navigation and click Start on any route. Metres from workouts completed after that date count toward your progress. Multiple journeys can run at the same time.

**Do journey metres count from my full history?**
No — only workouts completed after you clicked Start count. This is intentional so the journey feels like a real ongoing trip.

**Can I get more info about a waypoint?**
Yes — click any waypoint, on the map itself or in the list below it, to open a popup with its name, distance mark, and whether you've passed it, plus a link to look it up on Wikipedia.

**What's the "Journey Map" card on the dashboard?**
A small decorative map preview showing whichever active journey you're furthest along on (by percent complete). It's purely a visual teaser — not to scale, no real geography — and links through to that journey's full route page. It only appears once at least one journey is active.

---

### Feedback

**How do I report a bug or suggest a feature?**
Click the 💬 Feedback button in the navigation bar on any page. Fill in the category, an optional name, and your message. It goes directly to the Ergbook team.

---

## Known Issues

| # | Area | Issue | Status |
|---|---|---|---|
| 1 | Multi-user | Ergbook is single-user only in this release | Out of scope for alpha |
| 2 | Social / sharing | There are no sharing features — the app is for personal use only | Out of scope for alpha |

---

*Last updated: August 7, 2026*
*To report an issue not listed here, use the 💬 Feedback button in the app.*
