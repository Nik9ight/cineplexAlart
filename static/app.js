"use strict";

const $ = id => document.getElementById(id);
const paths = {
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  film: "M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM7 3v18M17 3v18M3 8h4m10 0h4M3 16h4m10 0h4M7 12h10",
  activity: "M2 12h5l3-9 4 18 3-9h5",
  settings: "M3 6h4m4 0h10M3 18h10m4 0h4M3 12h12m4 0h2M11 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM19 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM17 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  plus: "M12 4v16M4 12h16",
  calendar: "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM7 3v4M17 3v4M3 10h18M8 15h2",
  refresh: "M21 4v6h-6M3 20v-6h6M4 9a8.4 8.4 0 0 1 14-3l3 4M20 15a8.4 8.4 0 0 1-14 3l-3-4",
  lock: "M5 10h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1ZM7 10V7a5 5 0 0 1 10 0v3M12 14v3",
  pin: "M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Zm-5 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  bell: "M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM10 21a3 3 0 0 0 4 0",
  alarm: "M20 14a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 14V9M9 2h6m-3 0v4m6 2 2-2",
  right: "m9 6 6 6-6 6", left: "m15 6-6 6 6 6", x: "m6 6 12 12M6 18 18 6",
  telegram: "M2 11 22 3l-4 18-7-6 6-7-9 6-6-3ZM11 15l-1 5 4-3",
  mail: "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Zm-2 2 10 7 10-7",
  external: "M14 3h7v7M21 3 11 13M9 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
  trash: "M3 6h18M9 6V3h6v3m4 0-1 15H6L5 6m5 4v7m4-7v7",
  check: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Zm-15 0 3.5 3.5L17 9",
  error: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 7v6m0 4h.01",
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
document.querySelectorAll("[data-icon]").forEach(el => el.outerHTML = icon(el.dataset.icon));
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[c]);
const link = url => /^https?:\/\//i.test(url) ? esc(url) : "";
const tile = (name, color = "") => `<span class="tile ${color}">${icon(name)}</span>`;
const pill = (text, color = "") => `<span class="pill ${color}">${esc(text)}</span>`;
const empty = (name, text) => `<div class="empty">${icon(name)}${esc(text)}</div>`;
const pages = { overview: "Dashboard", watchlist: "Watchlist", activity: "Activity", settings: "Settings" };
const htmlCache = new WeakMap();
function fill(id, html) {
  const element = $(id);
  if (htmlCache.get(element) !== html) {
    element.innerHTML = html;
    htmlCache.set(element, html);
  }
}
let state, selected, filter = "all", modalAction, pending, timer, catalog = [], revision = 0;
let token = sessionStorage.getItem("adminToken") || "";
let emails = null;
const page = () => Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : "overview";
const current = () => state.movies.find(m => m.movie_key === selected);
const fmt = (date, options = { hour: "2-digit", minute: "2-digit", second: "2-digit" }) =>
  date ? new Intl.DateTimeFormat("en-GB", { timeZone: state.timezone, ...options }).format(new Date(date)) : "—";

function feedback(text, error = false) {
  if ($("modal").open) {
    $("formError").textContent = text;
    $("formError").hidden = false;
    return;
  }
  clearTimeout(timer);
  $("toast").textContent = text;
  $("toast").classList.toggle("bad", error);
  $("toast").hidden = false;
  timer = setTimeout(() => $("toast").hidden = true, 4300);
}

async function request(path, method = "GET", data) {
  const headers = {};
  if (path !== "/api/status") headers["X-Admin-Token"] = token;
  if (data) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method, headers, body: JSON.stringify(data), cache: "no-store" });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) lock();
    throw new Error(typeof result.detail === "string" ? result.detail : "Request failed. Check the values and try again.");
  }
  return result;
}

async function load() {
  const id = ++revision;
  try {
    const data = await request("/api/status");
    if (id !== revision) return;
    state = data;
    $("warning").hidden = true;
    render();
    if (page() === "settings" && emails) {
      reloadEmails(id).then(() => {
        if (id === revision && page() === "settings") renderSettings();
      }).catch(error => feedback(error.message, true));
    }
  } catch (error) {
    if (id !== revision) return;
    $("warning").textContent = "Tracker unreachable. Displayed results may be stale. Retrying in 10 seconds.";
    $("warning").hidden = false;
    $("pulse").className = "status bad";
    $("pulse").textContent = "Offline";
    console.error(error);
  }
}

const datePassed = m => !m.any_date && m.preferred_date && m.preferred_date < state.dhaka_today;
const alertLabel = m => [m.any_date && "Any date", m.preferred_date].filter(Boolean).join(" + ");
const dateButton = m => `<button class="link date-choice" data-action="date" data-key="${esc(m.movie_key)}"
  aria-label="Edit alerts for ${esc(m.title)}">${icon("calendar")}${esc(alertLabel(m))}</button>`;

function badge(m) {
  if (datePassed(m)) return pill("Date passed", "wait");
  if (!m.last_checked) return pill("Checking…");
  if (m.last_check_ok === false) return pill("Check failed", "bad");
  if (m.any_live) return pill("Tickets live", "good");
  return pill(m.found_on_site ? "Awaiting tickets" : "Not listed", "wait");
}
function poster(m) {
  return `<div class="poster">${icon("film")}${link(m.poster_url) ?
    `<img src="${link(m.poster_url)}" alt="" loading="lazy">` : ""}</div>`;
}
document.addEventListener("error", e => {
  if (e.target.tagName === "IMG") e.target.remove();
}, true);

function render() {
  if (!state) return;
  const view = page(), movies = state.movies;
  const movie = current() || movies[0];
  selected = movie?.movie_key;
  const failed = movies.some(m => m.last_check_ok === false);
  const running = movies.length && state.next_check;
  $("pulse").textContent = failed ? "Check failed" : state.checking ? "Checking…" : running ? "Monitoring" : "Idle";
  $("pulse").className = "status " + (failed ? "bad" : running ? "good" : "");
  $("auth").innerHTML = icon("lock") + (emails ? "Lock admin" : "Unlock admin");
  $("pageTitle").textContent = pages[view];
  $("pageActions").hidden = !["overview", "watchlist"].includes(view);
  $("checkNow").disabled = !movies.length || state.checking;
  const latest = movies.map(m => m.last_checked).filter(Boolean).sort().at(-1);
  $("subtitle").textContent = ({
    overview: `Last checked ${fmt(latest)}  ·  ${state.timezone}  ·  Every ${state.interval_minutes} min`,
    watchlist: "Select a movie to view its branch availability and booking links.",
    activity: "Recent movie checks and ticket alerts in " + state.timezone + ".",
    settings: "Manage monitoring, delivery and admin access."
  })[view];
  for (const id of Object.keys(pages)) $(id).hidden = id !== view;
  document.querySelectorAll("nav a").forEach(a => {
    if (a.hash === "#" + view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  if (view === "settings") return renderSettings();
  if (view === "activity") return renderHistory();
  if (view === "watchlist") {
    fill("watchlist", movies.map(m => `<div class="row">
      ${poster(m)}<div class="copy"><h3>${esc(m.title)}</h3>${dateButton(m)}<small>Checked ${fmt(m.last_checked)}</small></div>
      ${badge(m)}<div class="actions">
      <button class="btn" data-action="date" data-key="${esc(m.movie_key)}">${m.preferred_date ? "Edit alerts" : "Add date"}</button>
      <button class="btn" data-action="view" data-key="${esc(m.movie_key)}">View branches ${icon("right")}</button>
      ${removeButton(m)}</div></div>`).join("") || empty("film", "No movies tracked. Choose Add movie to begin."));
    return;
  }
  const metric = (label, value, art) => `<div class="metric"><div><div class="metric-label">${label}</div>
    <strong>${value}</strong></div>${art}</div>`;
  fill("metrics",
    metric("Movies tracked", movies.length, tile("film")) +
    metric("Branches watched", state.branches_watched.length, tile("pin", "blue")) +
    metric("Branch alerts", state.alerts_sent, tile("bell", "violet")) +
    metric("Next check", '<span id="countdown">—</span>',
      `<span class="ring"><svg viewBox="0 0 44 44" aria-hidden="true"><circle cx="22" cy="22" r="20"/>
        <circle id="progress" cx="22" cy="22" r="20" pathLength="100" stroke-dasharray="100"/></svg>${icon("alarm")}</span>`));
  tick();
  renderMovie(movie);
  fill("channels", channels());
  fill("recent", events().slice(0, 4).map(e => eventRow(e, true)).join("") || empty("activity", "No activity yet."));
}

function tick() {
  if (!state || !$("countdown") || page() !== "overview") return;
  const seconds = Math.max(0, Math.ceil((new Date(state.next_check) - Date.now()) / 1000));
  const idle = !state.next_check || !state.movies.length;
  const pad = n => String(n).padStart(2, "0");
  $("countdown").textContent = idle ? "—" : pad(Math.floor(seconds / 60)) + ":" + pad(seconds % 60);
  $("progress").style.strokeDashoffset = idle ? 100 : Math.max(0, 100 - seconds * 100 / (state.interval_minutes * 60));
}

function removeButton(movie) {
  return `<button class="square" data-action="remove" data-key="${esc(movie.movie_key)}" aria-label="Stop tracking ${esc(movie.title)}" title="Stop tracking">${icon("trash")}</button>`;
}

function renderMovie(m) {
  const index = state.movies.indexOf(m), total = state.movies.length;
  $("movieCount").textContent = total;
  fill("movieControls", total > 1 ? `<span class="muted">${index + 1} / ${total}</span>
    <button class="square" data-action="prev" aria-label="Previous movie">${icon("left")}</button>
    <button class="square" data-action="next" aria-label="Next movie">${icon("right")}</button>` :
    `<a class="link" href="#watchlist">View all ${icon("right")}</a>`);
  if (!m) {
    fill("spotlight", empty("film", "Add a movie to start checking for tickets."));
    fill("availability", "");
    return;
  }
  const groups = m.alert_groups?.length ? m.alert_groups : [{ preferred_date: m.preferred_date, branches: m.branches }];
  const available = new Set(groups.flatMap(g => g.branches.filter(b => b.status === "LIVE").map(b => b.branch))).size;
  const text = datePassed(m) ? "Choose another date to resume alerts." :
    !m.last_checked ? "Waiting for the first scan." : m.last_check_ok === false ?
    "Could not verify availability. The next scan will retry." :
    available ? `Tickets available at ${available} of ${m.branches.length} branches.` :
    `No bookable shows at ${m.branches.length} watched branches.`;
  fill("spotlight", `<div class="scene">
    ${link(m.backdrop_url) ? `<img class="backdrop" alt="" src="${link(m.backdrop_url)}">` : ""}
    ${poster(m)}
    <div class="copy">${badge(m)}<h2>${esc(m.title)}</h2>${dateButton(m)}<p>${text}</p>
      <div class="actions">${link(m.page_url) ? `<a class="btn" href="${link(m.page_url)}" target="_blank" rel="noopener">
      Official page ${icon("external")}</a>` : ""}${removeButton(m)}</div>
    </div></div>`);
  fill("availability", groups.map((group, i) => {
    const day = group.preferred_date;
    const heading = day ? "Preferred date · " + day : "Any date";
    return `<div class="panel-head"><h2>${esc(heading)}</h2>
      ${i === 0 ? `<button class="link" data-action="branches">${icon("settings")} Branches</button>` : ""}</div>` +
      (day && day < state.dhaka_today ? empty("calendar", "Date passed. Choose a new show date.") :
      group.branches.map(b => `<div class="row"><span class="pin">${icon("pin")}</span>
      <div class="copy"><h3>${esc(b.branch)}${b.is_primary ? '<span class="primary">Primary</span>' : ""}</h3>
      ${b.status === "LIVE" || b.detail?.startsWith("Link failed") ? `<small>${esc(b.detail)}</small>` : ""}</div>
      ${b.status === "LIVE" && link(b.booking_url) ?
        `<a class="btn booking" target="_blank" rel="noopener" href="${link(b.booking_url)}">Book now ${icon("external")}</a>` :
        pill(b.status === "NOT_LISTED" ? "Not listed" : "Not on sale", "wait")}</div>`).join("") ||
      empty("pin", "Branch results will appear after a successful check."));
  }).join(""));
}

function channels() {
  const mailActive = state.smtp_configured && state.recipients_count > 0;
  return `<div class="row">${tile("telegram", "blue")}<div class="copy"><h3>Telegram</h3><small>Private admin bot</small></div>
    ${pill(state.telegram_enabled ? "Active" : state.telegram_configured ? "Paused" : "Not set up", state.telegram_enabled ? "good" : "")}</div>
    <div class="row">${tile("mail", "violet")}<div class="copy"><h3>Email</h3>
    <small>${state.recipients_count} recipient${state.recipients_count === 1 ? "" : "s"}</small></div>
    ${pill(mailActive ? "Active" : state.smtp_configured ? "No recipients" : "Not set up", mailActive ? "good" : "")}</div>`;
}

function events() {
  const checks = state.checks.map(c => ({
    kind: "checks", date: c.checked_at, ok: c.ok, movie: c.title,
    title: c.ok ? "Check completed" : "Check failed", detail: c.title || "Scheduled scan"
  }));
  const alerts = state.notifications.map(n => {
    const movie = state.movies.find(m => m.movie_key === n.movie_key)?.title || n.movie_key;
    return { kind: "alerts", date: n.sent_at, ok: n.ok, movie,
      title: (n.recipient === "Telegram" ? "Telegram" : "Email") + (n.ok ? " alert sent" : " alert failed"),
      detail: [movie, n.preferred_date || "Any date", n.branch, n.recipient === "Telegram" ? "" : n.recipient].filter(Boolean).join(" · ") };
  });
  return [...alerts, ...checks].sort((a, b) => b.date.localeCompare(a.date));
}

function eventRow(e, compact = false) {
  const art = !e.ok ? tile("error") : e.kind === "alerts" ? tile("bell", "violet") : tile("check", "green");
  return `<div class="row event">${art}<div class="copy"><h3>${esc(e.title)}</h3><small>${esc(e.detail)}</small></div>
    <time datetime="${esc(e.date)}">${compact ? fmt(e.date) : fmt(e.date, {dateStyle:"medium", timeStyle:"medium"})}</time></div>`;
}

function renderHistory() {
  const items = events();
  const titles = [...new Set(items.map(e => e.movie).filter(Boolean))];
  const previous = $("activityMovie").value;
  fill("activityMovie", '<option value="">All movies</option>' + titles.sort().map(t => `<option>${esc(t)}</option>`).join(""));
  if (titles.includes(previous)) $("activityMovie").value = previous;
  const matches = items.filter(e => (!$("activityMovie").value || e.movie === $("activityMovie").value) &&
    (filter === "all" || e.kind === filter || (filter === "errors" && !e.ok)));
  fill("history", matches.map(e => eventRow(e)).join("") || empty("activity", "No matching activity."));
}

function renderSettings() {
  if (!emails) {
    fill("settings", `<section class="panel"><div class="padded">
      <h2>Admin access required</h2><p>Unlock to edit your watchlist, monitoring schedule and recipients.</p>
      <button class="btn accent" style="margin-top:16px" data-action="auth">${icon("lock")} Unlock admin</button>
      </div></section><section class="panel"><div class="panel-head"><h2>Alert channels</h2></div>${channels()}</section>`);
    return;
  }
  fill("settings", `<div class="stack">
    <section class="panel"><div class="panel-head"><h2>Monitoring</h2></div>
      <div class="row">${tile("alarm","green")}<div class="copy"><h3>Check interval</h3>
        <small>Every ${state.interval_minutes} min · ${esc(state.timezone)}</small></div>
        <button class="btn" data-action="interval">Edit</button></div>
      <div class="row">${tile("pin","blue")}<div class="copy"><h3>Branches</h3><small>${state.branches_watched.map(esc).join(", ")}</small>
        <small>Primary · ${esc(state.primary_branch || "None")}</small></div>
        <button class="btn" data-action="branches">Edit</button></div>
    </section>
    <section class="panel"><div class="panel-head"><h2>Email recipients <span class="count">${emails.length}</span></h2>
      <button class="btn" data-action="email">${icon("plus")} Add email</button></div>
      ${emails.map((email, i) => `<div class="row">${tile("mail","violet")}<div class="copy">${esc(email)}</div>
        <button class="square" data-action="delete-email" data-index="${i}" title="Remove email" aria-label="Remove ${esc(email)}">${icon("trash")}</button></div>`).join("") ||
        empty("mail","No email recipients yet.")}
      <div class="row"><button class="btn" data-action="test-email" ${state.smtp_configured ? "" : "disabled"}>Send test email</button>
        <small>${state.smtp_configured ? "SMTP configured" : "Configure SMTP on your server first."}</small></div>
    </section></div>
    <div class="stack">
      <section class="panel"><div class="panel-head"><h2>Alert channels</h2></div>${channels()}
        <div class="row">${state.telegram_configured ? `<button class="btn" data-action="toggle-telegram">${state.telegram_enabled ? "Pause" : "Resume"} Telegram</button>
          <button class="btn" data-action="test-telegram">Send test</button>` :
          '<p class="hint">Set the Telegram bot token and admin ID on your server to enable private alerts.</p>'}</div>
      </section>
      <section class="panel"><div class="panel-head"><h2>Admin session</h2></div><div class="padded">
        <p>Your token is stored in this tab. Lock the dashboard before leaving a shared computer.</p>
        <button class="btn" style="margin-top:16px" data-action="auth">${icon("lock")} Lock admin</button>
      </div></section>
    </div>`);
}

function closeModal() {
  if (modalAction === "unlock" && !emails) token = "";
  $("modal").close();
  $("modalBody").replaceChildren();
  modalAction = null;
  pending = null;
}
function show(title, body, action) {
  modalAction = action;
  $("modalTitle").textContent = title;
  $("formError").hidden = true;
  $("modalBody").innerHTML = `<form class="padded" id="modalForm">${body}</form>`;
  if (!$("modal").open) $("modal").showModal();
  $("modalBody").querySelector("input:not([type=checkbox])")?.focus();
}
const confirmButtons = label => `<div class="actions"><button type="button" class="btn" data-action="close">Cancel</button>
  <button type="submit" class="btn accent">${label}</button></div>`;
function lock() {
  token = "";
  emails = null;
  sessionStorage.removeItem("adminToken");
  if (modalAction !== "unlock") closeModal();
  if ($("settings").childElementCount) fill("settings", "");
  render();
}
function unlock(next) {
  pending = next;
  show("Unlock admin", `<p>Use the admin token from your server configuration.</p>
    <label class="field">Admin token<input type="password" id="token" required autocomplete="off"></label>
    ${confirmButtons("Unlock")}`, "unlock");
}
async function reloadEmails(refreshId) {
  const activeToken = token;
  const data = await request("/api/recipients");
  if (refreshId !== undefined && refreshId !== revision) return;
  if (token === activeToken && activeToken) emails = data.emails;
}

async function afterChange(message) {
  closeModal();
  feedback(message);
  await load();
}

function renderCatalog() {
  const search = $("search").value.trim().toLowerCase();
  const selection = $("listing").value;
  const films = catalog.filter(m => (!selection || m.status === selection) &&
    [m.title, m.alternate, m.slug].some(t => t?.toLowerCase().includes(search)));
  $("results").innerHTML = films.map(m => {
    const watched = state.movies.find(item => item.movie_key === m.slug || item.page_url?.replace(/\/$/, "").endsWith("/" + m.slug));
    const action = watched
      ? `<button type="button" class="btn" data-action="date" data-key="${esc(watched.movie_key)}">
          ${watched.preferred_date ? "Edit alerts" : "Add date"}</button>`
      : `<button type="button" class="btn" data-action="track" data-slug="${esc(m.slug)}">${icon("plus")} Track</button>`;
    return `<div class="row">${poster(m)}<div class="copy"><h3>${esc(m.title)}</h3>
      <small>${esc([m.status, m.release].filter(Boolean).join(" · "))}</small>
      ${watched ? `<small>Tracking · ${esc(alertLabel(watched))}</small>` : ""}</div>${action}</div>`;
  }).join("") || empty("film", "No matching movies.");
}
const dateField = (movie = {}) => `<label class="row"><input type="checkbox" name="any_date"
  ${movie.any_date !== false ? "checked" : ""}>Any date alert</label>
  <label class="field">Preferred date alert (Dhaka, optional)
    <input type="date" name="preferred_date" min="${esc(state.dhaka_today)}" value="${esc(movie.preferred_date)}">
  </label><p class="hint">Enable both to receive two separate alerts, even for the same show.</p>`;

function alertOptions(form) {
  const preferred_date = form.elements.preferred_date.value || null;
  const any_date = form.elements.any_date.checked;
  if (!preferred_date && !any_date) throw new Error("Choose a preferred date or enable Any date.");
  return { preferred_date, any_date };
}

async function openCatalog() {
  show("Add movie", '<p>Loading the Star Cineplex catalog…</p>', "loading");
  const films = await request("/api/admin/catalog");
  if (modalAction !== "loading") return;
  catalog = films;
  show("Add movie", `<div class="line"><input type="search" id="search" aria-label="Search movies" placeholder="Search movies…">
    <select id="listing" aria-label="Release status"><option value="">All movies</option><option>Now showing</option>
    <option>Coming soon</option></select></div>${dateField()}<div class="catalog" id="results"></div>`, "catalog");
  $("search").oninput = $("listing").onchange = renderCatalog;
  renderCatalog();
}

async function openBranches() {
  show("Edit branches", "<p>Loading Star Cineplex branches…</p>", "loading-branches");
  const names = await request("/api/admin/branches");
  if (modalAction !== "loading-branches") return;
  show("Edit branches", `<p>Choose branches for all watched movies. The primary branch appears first in alerts.</p>
    <div id="choices">${names.map(name => `<label class="row"><input type="checkbox" name="branch"
    value="${esc(name)}" ${state.branches_watched.includes(name) ? "checked" : ""}>${esc(name)}</label>`).join("")}</div>
    <label class="field">Primary branch<select id="primary" name="primary" required></select></label>
    ${confirmButtons("Save branches")}`, "branches");
  function options() {
    const chosen = $("primary").value || state.primary_branch;
    const checked = [...$("choices").querySelectorAll(":checked")].map(el => el.value);
    $("primary").innerHTML = checked.map(name => `<option ${name === chosen ? "selected" : ""}>${esc(name)}</option>`).join("");
    $("modalForm").querySelector("[type=submit]").disabled = !checked.length;
  }
  $("choices").onchange = options;
  options();
}

async function perform(action, target) {
  if (action === "close") return closeModal();
  if (action === "auth") return emails ? lock() : unlock();
  if (!state) return feedback("Waiting for the tracker to connect.", true);
  const movie = state.movies.find(m => m.movie_key === target?.dataset.key);
  if (target?.hasAttribute("data-key") && !movie) return feedback("This movie is no longer on your watchlist.", true);
  if (["next", "prev", "view"].includes(action)) {
    const list = state.movies;
    const index = (list.indexOf(current()) + (action === "next" ? 1 : -1) + list.length) % list.length;
    selected = (movie || list[index]).movie_key;
    location.hash = "overview";
    return render();
  }
  if (!emails) return unlock(() => perform(action, target));
  switch (action) {
    case "check": {
      const r = await request("/api/check-now", "POST");
      return afterChange(r.ok ? "Watchlist checked." : "Some checks failed. See Activity for details.");
    }
    case "add": return openCatalog();
    case "track": {
      const slug = target.dataset.slug;
      const field = $("modalForm").elements.preferred_date;
      if (!field.reportValidity()) return;
      await request("/api/admin/movies/" + encodeURIComponent(slug), "POST", alertOptions($("modalForm")));
      selected = slug;
      return afterChange("Movie added to your watchlist.");
    }
    case "date": {
      const picked = modalAction === "catalog" && $("modalForm").elements.preferred_date.value;
      pending = movie.movie_key;
      return show("Movie alerts", `<h3>${esc(movie.title)}</h3>
        ${dateField(picked ? { ...movie, preferred_date: picked } : movie)}
        <button class="link" type="button" data-action="clear-date">Use any date only</button>
        ${confirmButtons("Save alerts")}`, "date");
    }
    case "clear-date":
      $("modalForm").elements.preferred_date.value = "";
      $("modalForm").elements.any_date.checked = true;
      return;
    case "remove": {
      pending = movie.movie_key;
      return show("Stop tracking?", `<p>Remove <b>${esc(movie.title)}</b> from the watchlist? Your alert history will be kept.</p>
        ${confirmButtons("Remove movie")}`, "remove");
    }
    case "branches": return openBranches();
    case "interval":
      return show("Check interval", `<label class="field">Minutes between checks
        <input name="minutes" type="number" min="1" max="1440" required step="1" value="${state.interval_minutes}"></label>
        ${confirmButtons("Save interval")}`, "interval");
    case "email":
    case "test-email":
      return show(action === "email" ? "Add recipient" : "Send test email", `<label class="field">Email address
        <input type="email" name="email" placeholder="name@example.com" required></label>
        ${confirmButtons(action === "email" ? "Add recipient" : "Send test")}`, action);
    case "delete-email":
      pending = emails[Number(target.dataset.index)];
      return show("Remove recipient?", `<p>${esc(pending)} will stop receiving email alerts.</p>${confirmButtons("Remove")}`, action);
    case "toggle-telegram":
      await request("/api/admin/settings", "PUT", { telegram_alerts: !state.telegram_enabled });
      return afterChange("Telegram alerts updated.");
    case "test-telegram":
      return show("Send test alert?", `<p>Send a test message to the configured Telegram admin chat.</p>${confirmButtons("Send test")}`, action);
  }
}

async function submit(form) {
  const data = new FormData(form);
  switch (modalAction) {
    case "unlock": {
      token = $("token").value.trim();
      if (!token) throw new Error("Enter your admin token.");
      await reloadEmails();
      if (!emails || !form.isConnected) return;
      sessionStorage.setItem("adminToken", token);
      const next = pending;
      closeModal();
      render();
      if (next) return next();
      return feedback("Admin unlocked.");
    }
    case "date":
      await request("/api/admin/movies/" + encodeURIComponent(pending) + "/date", "PUT", alertOptions(form));
      return afterChange("Movie alerts saved.");
    case "remove":
      await request("/api/admin/movies/" + encodeURIComponent(pending), "DELETE");
      return afterChange("Movie removed.");
    case "interval":
      await request("/api/admin/settings", "PUT", { check_minutes: Number(data.get("minutes")) });
      return afterChange("Check interval saved.");
    case "branches":
      await request("/api/admin/settings", "PUT", { known_branches: data.getAll("branch"), primary_keyword: data.get("primary") });
      return afterChange("Branch preferences saved.");
    case "email":
    case "delete-email": {
      const add = modalAction === "email";
      if (add) await request("/api/recipients", "POST", { email: data.get("email") });
      else await request("/api/recipients/" + encodeURIComponent(pending), "DELETE");
      await reloadEmails();
      return afterChange(add ? "Email recipient saved." : "Recipient removed.");
    }
    case "test-email":
      await request("/api/test-email", "POST", { email: data.get("email") });
      return afterChange("Test email sent.");
    case "test-telegram":
      await request("/api/admin/test-telegram", "POST");
      return afterChange("Telegram test sent.");
  }
}

async function execute(button, task) {
  if (button?.disabled) return;
  if (button) button.disabled = true;
  $("formError").hidden = true;
  try {
    await task();
  } catch (error) {
    feedback(error.message || "Something went wrong.", true);
  } finally {
    if (button) button.disabled = false;
  }
}

document.addEventListener("click", e => {
  const button = e.target.closest("[data-action]");
  if (button) execute(button, () => perform(button.dataset.action, button));
  const segment = e.target.closest("[data-filter]");
  if (segment) {
    filter = segment.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach(el => el.setAttribute("aria-pressed", el === segment));
    renderHistory();
  }
});
$("modal").addEventListener("submit", e => {
  e.preventDefault();
  execute(e.submitter, () => submit(e.target));
});
$("modal").addEventListener("cancel", e => { e.preventDefault(); closeModal(); });
$("activityMovie").onchange = renderHistory;
window.onhashchange = () => { render(); window.scrollTo(0, 0); };
if (token) reloadEmails().then(render).catch(() => lock());
load();
setInterval(load, 10000);
setInterval(tick, 1000);
