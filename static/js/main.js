/* Row Tracker — main.js */

// ---- CSRF ----
// For fetch() calls that send no form body (e.g. bare POST triggers) to
// carry the token from the <meta> tag set in base.html — Flask-WTF checks
// this header when there's no form-encoded csrf_token field to read.
function csrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.content : "";
}

// ---- Theme: light, dark, or match the device ----

function resolveTheme(pref) {
  if (pref === "system") {
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }
  return pref === "light" ? "light" : "dark";
}

function applyTheme(pref) {
  const theme = resolveTheme(pref);
  document.documentElement.setAttribute("data-theme", theme);
  updateThemeIcon(theme);
}

function setThemePref(pref) {
  localStorage.setItem("eb-theme", pref);
  applyTheme(pref);
}

// The nav button still flips between light and dark; the Settings page also offers "match my device".
function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme");
  setThemePref(current === "dark" ? "light" : "dark");
}

function updateThemeIcon(theme) {
  const icon = document.querySelector(".theme-icon");
  if (icon) icon.textContent = theme === "dark" ? "☀️" : "🌙";
}

// Restore saved theme on load, and follow the device if that is the choice
(function () {
  const saved = localStorage.getItem("eb-theme") || localStorage.getItem("rt-theme") || "dark";
  applyTheme(saved);
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", function () {
      if (localStorage.getItem("eb-theme") === "system") applyTheme("system");
    });
  }
})();

// ---- PWA install support ----
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch((err) => {
      console.warn("Service worker registration failed:", err);
    });
  });
}

// ── Shared theme-color reader for Chart.js instances ────────────────────
// Canvas colors must be resolved strings (Chart.js can't consume raw
// var(...) syntax), so every chart re-reads these from the live CSS
// custom properties instead of hardcoding a duplicate palette guess.
function cssVar(name, fallback) {
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return val || fallback;
}

// ── Journey waypoint modal ──────────────────────────────────────────────
// Delegated so it works on every journey route page without per-page
// init code — .wp-hit is used on both SVG waypoint markers and the
// waypoint-timeline rows.
document.addEventListener("click", function (e) {
  const hit = e.target.closest(".wp-hit");
  if (!hit) return;
  openWaypointModal(hit.dataset);
});

let waypointModalToken = 0;

function openWaypointModal(data) {
  const backdrop = document.getElementById("waypointModalBackdrop");
  const modal    = document.getElementById("waypointModal");
  if (!backdrop || !modal) return;

  const passed = data.passed === "true";
  document.getElementById("waypointModalTitle").textContent = `${data.emoji} ${data.name}`;
  document.getElementById("waypointModalKm").textContent = `${Number(data.km).toLocaleString()} km mark`;

  const statusEl = document.getElementById("waypointModalStatus");
  statusEl.textContent = passed ? "✓ Passed" : "Not yet reached";
  statusEl.className = "waypoint-modal-status " + (passed ? "wpt-passed" : "wpt-locked");

  // Strip decorative suffixes/parentheticals so the search lands on the
  // actual place (e.g. "St. Louis, MO — Gateway Arch" -> "St. Louis, MO").
  const wikiTerm = data.name.split("—")[0].split(" (")[0].split(" / ")[0].trim();
  document.getElementById("waypointModalWikiLink").href =
    "https://en.wikipedia.org/wiki/Special:Search/" + encodeURIComponent(wikiTerm);

  const banner = document.getElementById("waypointModalBanner");
  banner.style.display = "none";
  banner.onload = null;
  banner.onerror = null;
  banner.removeAttribute("src");
  const token = ++waypointModalToken;
  fetch(`https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(wikiTerm)}`)
    .then(r => (r.ok ? r.json() : null))
    .then(json => {
      // A later click may have opened a different waypoint before this
      // resolved — don't paint a stale image over it.
      if (token !== waypointModalToken) return;
      const src = json && json.thumbnail && json.thumbnail.source;
      if (!src) return;

      // The API's default thumbnail is ~330px wide — plenty grainy for a
      // 600px-wide banner. Asking Wikimedia's thumb service to render a
      // different, not-already-cached width for a hotlinked request
      // reliably 503s (their on-demand thumbnailing isn't open to
      // external callers this way), so use the original full-resolution
      // file instead — it's a direct file fetch with no render step, and
      // object-fit:cover downsizes it for display regardless of its
      // native size. Fall back to the known-good default thumbnail if
      // the original is somehow unavailable.
      const sharpSrc = json.originalimage && json.originalimage.source;
      banner.onerror = () => {
        if (token !== waypointModalToken) return;
        banner.onerror = null;
        banner.src = src;
      };
      banner.onload = () => {
        if (token !== waypointModalToken) return;
        banner.style.display = "";
      };
      banner.src = sharpSrc || src;
    })
    .catch(() => {});

  backdrop.classList.add("day-modal-backdrop--open");
  modal.classList.add("day-modal--open");
}

function closeWaypointModal() {
  document.getElementById("waypointModalBackdrop").classList.remove("day-modal-backdrop--open");
  document.getElementById("waypointModal").classList.remove("day-modal--open");
}
