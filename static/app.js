const $ = (id) => document.getElementById(id);
let state = null;
let selectedMovie = null;
let token = sessionStorage.getItem("adminToken") || "";

const fmt = (iso, tz) => iso ? new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium", timeStyle: "short", timeZone: tz || "Asia/Dhaka" }).format(new Date(iso)) : "—";
const LABEL = { LIVE: "LIVE", NOT_LIVE: "NOT LIVE YET", NOT_LISTED: "NOT LISTED" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-Admin-Token": token, ...(opts.headers || {}) } });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}

async function load() {
  try {
    state = await (await fetch("/api/status")).json();
    render();
  } catch { $("pulse").textContent = "Server unreachable — retrying…"; }
}

function renderWatchlist(movies) {
  const nav = $("watchlist");
  nav.hidden = movies.length < 2;
  const items = movies.map(m => {
    const label = m.any_live ? "Tickets live" : m.last_check_ok === false ? "Check failed"
      : m.last_checked ? "Not live yet" : "Checking…";
    return `<button class="btn" data-key="${esc(m.movie_key)}" aria-pressed="${m.movie_key === selectedMovie}">
      <span>${esc(m.title)}</span><small class="${m.any_live ? "available" : ""}">${label}</small></button>`;
  }).join("");
  if (nav.dataset.items !== items) {
    nav.innerHTML = items;
    nav.dataset.items = items;
  }
}

$("watchlist").onclick = event => {
  const button = event.target.closest("button");
  if (!button) return;
  selectedMovie = button.dataset.key;
  render();
  $("watchlist").querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
};

function render() {
  const movies = state.movies;
  const movie = movies.find(m => m.movie_key === selectedMovie) || movies[0];
  selectedMovie = movie?.movie_key ?? null;
  renderWatchlist(movies);
  const s = { ...state, ...movie, movie: movie || state.movie }, tz = s.timezone;
  document.querySelector(".hero").hidden = !movie;
  $("branches").parentElement.hidden = !movie;
  $("movieTitle").textContent = s.movie.title;
  const poster = $("poster");
  if (!s.movie.poster_url) {
    poster.textContent = s.movie.title;
  } else if (poster.firstElementChild?.src !== s.movie.poster_url) {
    const image = new Image();
    image.alt = s.movie.title + " poster";
    image.onerror = () => { if (poster.contains(image)) poster.textContent = s.movie.title; };
    image.src = s.movie.poster_url;
    poster.replaceChildren(image);
  }
  $("lastChecked").textContent = fmt(s.last_checked, tz);
  $("nextCheck").textContent = fmt(s.next_check, tz);
  $("interval").textContent = `Every ${s.interval_minutes} min`;
  $("rcount").textContent = s.recipients_count;
  $("pulse").textContent = s.last_check_ok === false ? "Last check failed — will retry"
    : s.telegram_enabled ? (s.smtp_configured && s.recipients_count ? "Telegram and email alerts on" : "Telegram alerts on")
    : !s.smtp_configured ? "Email delivery needs SMTP setup"
    : !s.recipients_count ? "Add an email to receive alerts" : "Monitoring on the server";
  const link = $("officialLink");
  link.hidden = !s.movie.page_url;
  if (s.movie.page_url) link.href = s.movie.page_url;

  const b = $("banner");
  if (!movie) {
    b.className = "banner wait";
    $("bannerTitle").textContent = "Your watchlist is empty";
    $("bannerSub").textContent = "Send /movies to your Telegram bot and choose a film to track.";
  } else if (s.last_check_ok === false) {
    b.className = "banner err";
    $("bannerTitle").textContent = "Check failed";
    $("bannerSub").textContent = (s.last_check_message || "") + " — availability is unknown.";
  } else if (s.any_live) {
    b.className = "banner live";
    $("bannerTitle").textContent = "TICKETS ARE LIVE";
    $("bannerSub").textContent = "Booking links are verified below.";
  } else if (s.last_checked && !s.movie.found_on_site) {
    b.className = "banner wait";
    $("bannerTitle").textContent = "Not on the website yet";
    $("bannerSub").textContent = "The movie page hasn't appeared. We'll keep checking.";
  } else {
    b.className = "banner wait";
    $("bannerTitle").textContent = "Not live yet";
    $("bannerSub").textContent = "Each check sends alerts for newly verified bookings.";
  }

  $("branches").innerHTML = s.branches.length ? s.branches.map(x => `
    <div class="branch ${x.is_primary ? "primary" : ""}">
      <h3>${esc(x.branch)}${x.is_primary ? '<span class="tag">PRIMARY</span>' : ""}</h3>
      <span class="status s-${x.status}"><i></i>${LABEL[x.status] || x.status}</span>
      <div class="detail">${esc(x.detail)}</div>
      ${x.status === "LIVE" && x.booking_url ? `<a class="btn go" target="_blank" rel="noopener" href="${esc(x.booking_url)}">Book now ↗</a>` : ""}
    </div>`).join("") : '<p class="muted">First check is running…</p>';

  const history = s.notifications.filter(n => n.movie_key === selectedMovie);
  $("history").innerHTML = history.length ? history.map(n => `
    <div class="h-item ${n.ok ? "" : "fail"}">
      <b>${esc(n.branch)} → ${esc(n.recipient)}</b>
      <small>${n.ok ? "Sent" : "Failed: " + esc(n.error)} · ${fmt(n.sent_at, tz)}</small>
    </div>`).join("") : '<p class="muted">No alerts sent yet.</p>';
  tick();
}

function tick() {
  if (!state || !state.next_check) { $("countdown").textContent = ""; return; }
  const ms = new Date(state.next_check) - Date.now();
  if (ms <= 0) { $("countdown").textContent = "running…"; return; }
  const m = Math.floor(ms / 60000), s = Math.floor(ms % 60000 / 1000);
  $("countdown").textContent = `in ${m}m ${String(s).padStart(2, "0")}s`;
}

async function loadEmails() {
  try {
    const d = await api("/api/recipients");
    $("adminPanel").hidden = false;
    $("emails").innerHTML = d.emails.map(e => `<li><span>${esc(e)}</span><button data-e="${esc(e)}" title="Remove">✕</button></li>`).join("") || '<li class="muted">No emails yet</li>';
    $("adminMsg").textContent = "";
    sessionStorage.setItem("adminToken", token);
  } catch (e) { $("adminPanel").hidden = true; $("adminMsg").textContent = e.message; }
}

$("unlock").onclick = () => { token = $("token").value.trim(); loadEmails(); };
$("addEmail").onclick = async () => {
  try { await api("/api/recipients", { method: "POST", body: JSON.stringify({ email: $("newEmail").value }) });
    $("newEmail").value = ""; await loadEmails(); load(); } catch (e) { $("adminMsg").textContent = e.message; }
};
$("emails").onclick = async (ev) => {
  const e = ev.target.dataset.e; if (!e) return;
  await api("/api/recipients/" + encodeURIComponent(e), { method: "DELETE" }); loadEmails(); load();
};
$("checkNow").onclick = async () => {
  $("adminMsg").textContent = "Checking the official site…";
  try { const r = await api("/api/check-now", { method: "POST" });
    $("adminMsg").textContent = r.ok ? "Watchlist checked." : "Some checks failed. Review the watchlist."; load(); } catch (e) { $("adminMsg").textContent = e.message; }
};
$("testMail").onclick = async () => {
  const to = $("newEmail").value || prompt("Send test email to:"); if (!to) return;
  try { await api("/api/test-email", { method: "POST", body: JSON.stringify({ email: to }) }); $("adminMsg").textContent = "Test email sent."; }
  catch (e) { $("adminMsg").textContent = e.message; }
};

if (token) loadEmails();
load(); setInterval(load, 10000); setInterval(tick, 1000);
