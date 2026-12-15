"""Telegram Bot API transport and private, owner-only tracker commands."""
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Thread
from zoneinfo import ZoneInfo

import httpx

from . import catalog
from .catalog import Film
from .config import EMAIL_RE, Settings
from .db import Database
from .scraper import STOREFRONT

log = logging.getLogger(__name__)
# HTTPX logs request URLs at INFO. Telegram puts the credential in the path.
logging.getLogger("httpx").addFilter(lambda record: "api.telegram.org/bot" not in record.getMessage())

HELP = """Star Cineplex tracker
/movies — browse the active catalog
/nowshowing or /upcoming — filter by release status
/search Avengers — search by title
/watchlist — see or remove tracked movies
/addmovie avengers-doomsday [YYYY-MM-DD] — track any date plus an optional date
/date avengers-doomsday YYYY-MM-DD — set a separate preferred alert (Dhaka)
/date avengers-doomsday any — return to Any date only
/anydate avengers-doomsday on or off — toggle the general alert
/removemovie avengers-doomsday — stop tracking one film
/status — latest check and booking links
/check — check now
/settings — current preferences
/movie avengers-doomsday — make this the first watched film
/branches — list available branches
/branches Bashundhara City, SKS Tower — replace watched branches
/primary SKS Tower — prioritize a watched branch
/interval 1 — minutes between checks (1–1440)
/alerts on or /alerts off — Telegram alerts
/test — test Telegram delivery
/emails — list email recipients
/addemail name@example.com
/removeemail name@example.com
/reset — restore the default movie and server preferences
/help — show commands"""


class TelegramError(Exception):
    """Safe to display. Never include the API URL or the response body."""


def api(token: str, method: str, **payload):
    try:
        response = httpx.post(f"https://api.telegram.org/bot{token}/{method}",
                              json=payload, timeout=payload.get("timeout", 0) + 8)
        if not response.is_success:
            raise TelegramError(f"Telegram returned HTTP {response.status_code}")
        data = response.json()
        if not data.get("ok"):
            raise TelegramError("Telegram rejected the request")
        return data["result"]
    except (httpx.HTTPError, ValueError, KeyError, AttributeError):
        raise TelegramError("Telegram request failed") from None


@dataclass
class Menu:
    text: str
    buttons: list

    def payload(self):
        return {"text": self.text, "reply_markup": {"inline_keyboard": self.buttons},
                "link_preview_options": {"is_disabled": True}}


def send_message(token: str, chat_id: int, text: str | Menu):
    if isinstance(text, Menu):
        return api(token, "sendMessage", chat_id=chat_id, **text.payload())
    options = {}
    if text == HELP:
        options["reply_markup"] = {
            "keyboard": [["/status", "/check"], ["/movies", "/watchlist"], ["/nowshowing", "/upcoming"],
                         ["/settings", "/branches"], ["/test", "/help"]],
            "resize_keyboard": True,
        }
    while text:
        end = len(text)
        if end > 4000:
            end = max(text.rfind("\n\n", 0, 4000), 0) or 4000
        api(token, "sendMessage", chat_id=chat_id, text=text[:end],
            link_preview_options={"is_disabled": True}, **options)
        text = text[end:].lstrip()


def send_alert(s: Settings, branches):
    lines = [f"🎟 Tickets live • {s.movie_title}\n{s.alert_label}"]
    for b in branches:
        label = " ★" if b.is_primary else ""
        lines.append(f"{b.name}{label}\n{b.detail}\n{b.booking_url}")
    send_message(s.telegram_bot_token, s.telegram_admin_id, "\n\n".join(lines))


def branch_names(s: Settings) -> list[str]:
    venues = httpx.get(f"{STOREFRONT}/catalog/api/venues", timeout=8).raise_for_status().json()
    names = []
    for v in venues:
        if v["isActive"]:
            full = v["name"]["en"]
            # Keep existing branch labels stable for the notification history.
            names.append(next((n for n in s.known_branches if n.casefold() in full.casefold()),
                              full.split(",")[0]))
    return names


class Bot:
    def __init__(self, settings: Settings, db: Database, check, configure):
        self.base = settings
        self.db = db
        self.check = check
        self.configure = configure
        self.stop = Event()
        self.worker = Thread(target=self.poll, name="telegram", daemon=True)
        # Bind buttons to the specific set of results the owner saw.
        self.menus = {}

    def poll(self):
        offset = 0
        while not self.stop.is_set():
            try:
                updates = api(self.base.telegram_bot_token, "getUpdates", offset=offset,
                              timeout=10, allowed_updates=["message", "callback_query"])
                for update in updates:
                    if self.stop.is_set():
                        return
                    offset = update["update_id"] + 1
                    if "callback_query" in update:
                        self.callback(update["callback_query"])
                    else:
                        self.handle(update.get("message", {}))
            except TelegramError as exc:
                log.warning("Telegram polling or reply failed: %s", exc)
                self.stop.wait(10)
            except Exception as exc:
                log.warning("Telegram update failed (%s)", type(exc).__name__)
                self.stop.wait(10)

    def handle(self, message: dict):
        chat = message.get("chat", {})
        uid = message.get("from", {}).get("id")
        text = message.get("text", "").strip()
        if (chat.get("type") != "private" or not uid or chat.get("id") != uid
                or not text.startswith("/") or time.time() - message.get("date", 0) > 300):
            return
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd == "/id" or (cmd == "/start" and not self.base.telegram_admin_id):
            reply = f"Your Telegram user ID is {uid}."
        elif uid != self.base.telegram_admin_id:
            return
        else:
            try:
                reply = self.command(cmd, arg)
            except (httpx.HTTPError, KeyError, TypeError):
                reply = "Could not verify the listing with Star Cineplex. Try again later."
            except ValueError as exc:
                reply = str(exc)
        send_message(self.base.telegram_bot_token, uid, reply)

    def watched(self):
        return self.base.watched(self.db.preferences())

    def change_movie(self, action: str, film: Film, **alerts) -> str:
        try:
            if not self.configure(lambda prefs: catalog.edit_watchlist(self.base, prefs, action, film, **alerts)):
                return "A check is running. Try again in a moment."
        except ValueError as exc:
            return str(exc)
        watched = self.watched()
        movie = next((m for m in watched if Film(m.movie_title, m.movie_url).slug == film.slug), None)
        change = f"Tracking {film.title} · {movie.alert_label}" if movie else f"Removed {film.title}"
        return f"{change}. {len(watched)} on your watchlist."

    def browse(self, cmd: str, arg: str) -> Menu | str:
        label = catalog.SECTIONS[cmd]
        if cmd == "/search":
            if not arg:
                return "Enter a title, for example /search Avengers."
            label = f"Search • {arg[:80]}"
        if cmd == "/watchlist":
            films = [Film(m.movie_title, m.movie_url) for m in self.watched()]
        else:
            films = catalog.listings(cmd, arg)
            if not films:
                return "No movies found. Try /movies or another search."
        key = secrets.token_hex(6)
        if len(self.menus) >= 32:
            self.menus.pop(next(iter(self.menus)))
        self.menus[key] = (label, films, cmd == "/watchlist")
        return self.page(key, 0)

    def page(self, key: str, page: int) -> Menu:
        label, films, only_watched = self.menus[key]
        watched = {Film(m.movie_title, m.movie_url).slug: m.alert_label for m in self.watched()}
        rows = [(i, f) for i, f in enumerate(films) if not only_watched or f.slug in watched]
        if not rows:
            return Menu("Your watchlist is empty. Use /movies to track a film.", [])
        size = 5
        pages = (len(rows) + size - 1) // size
        page = min(page, pages - 1)
        count = "1 film" if len(rows) == 1 else f"{len(rows)} films"
        lines = [f"{label} · {count} · {page + 1}/{pages}"]
        buttons = []
        for number, (index, film) in enumerate(rows[page * size:(page + 1) * size], 1):
            active = film.slug in watched
            tracking = f"Tracking · {watched[film.slug]}" if active else ""
            details = " · ".join(x for x in (film.status, film.release, tracking) if x)
            if active:
                details += f"\n/date {film.slug} YYYY-MM-DD or any"
            if only_watched:
                details += f"\n/anydate {film.slug} on or off"
            lines.append(f"{number}. {film.title}\n{details}")
            action, verb = ("remove", "Remove") if active else ("add", "🔔 Track")
            buttons.append([
                {"text": f"{verb} {number}", "callback_data": f"{key}:{action}:{index}:{page}"},
                {"text": f"View movie {number} ↗", "url": film.url},
            ])
        nav = []
        for target, name in [(page - 1, "‹ Previous"), (page + 1, "Next ›")]:
            if 0 <= target < pages:
                nav.append({"text": name, "callback_data": f"{key}:page:0:{target}"})
        if nav:
            buttons.append(nav)
        return Menu("\n\n".join(lines), buttons)

    def callback(self, query: dict):
        token = self.base.telegram_bot_token
        uid = self.base.telegram_admin_id
        message = query.get("message", {})
        chat = message.get("chat", {})
        if (not uid or query.get("from", {}).get("id") != uid or chat.get("id") != uid
                or chat.get("type") != "private" or not message.get("message_id")):
            return
        try:
            key, action, index, page = query.get("data", "").split(":")
            index, page = int(index), int(page)
            films = self.menus[key][1]
            if action not in {"page", "add", "remove"} or not (0 <= index < len(films)) or page < 0:
                raise ValueError
        except (ValueError, KeyError):
            api(token, "answerCallbackQuery", callback_query_id=query["id"],
                text="This list expired. Use /movies or /watchlist again.")
            return
        answer = {} if action == "page" else {"text": self.change_movie(action, films[index])[:180]}
        api(token, "answerCallbackQuery", callback_query_id=query["id"], **answer)
        menu = self.page(key, page)
        if menu.text != message.get("text"):
            api(token, "editMessageText", chat_id=uid, message_id=message["message_id"], **menu.payload())

    def command(self, cmd: str, arg: str) -> str | Menu:
        if cmd in catalog.SECTIONS:
            return self.browse(cmd, arg)
        if cmd in ("/date", "/anydate"):
            args = arg.split()
            if cmd == "/anydate" and (len(args) != 2 or args[1].lower() not in {"on", "off"}):
                return "Use /anydate movie-slug on or /anydate movie-slug off."
            if len(args) != 2:
                return "Use /date movie-slug YYYY-MM-DD or /date movie-slug any. See /watchlist for slugs."
            slug = catalog.slug_for(args[0])
            movie = next((m for m in self.watched() if Film(m.movie_title, m.movie_url).slug == slug), None)
            if not movie:
                return "That movie is not on your watchlist. Use /addmovie first."
            if cmd == "/anydate":
                changes = {"any_date": args[1].lower() == "on"}
            elif args[1].lower() == "any":
                changes = {"preferred_date": None, "any_date": True}
            else:
                changes = {"preferred_date": args[1]}
            try:
                if not self.configure(lambda prefs: catalog.set_alerts(self.base, prefs, movie.movie_key, **changes)):
                    return "A check is running. Try again in a moment."
            except ValueError as exc:
                return str(exc)
            updated = next((m for m in self.watched() if m.movie_key == movie.movie_key), None)
            return f"{movie.movie_title} · {updated.alert_label} (Dhaka)" if updated else "Movie removed."
        if cmd in ("/addmovie", "/movie"):
            args = arg.split()
            film = catalog.lookup(args[0] if args else "")
            if len(args) > 3 or (len(args) == 3 and args[2].lower() != "only"):
                return "Use /addmovie movie-slug YYYY-MM-DD only for preferred-date alerts alone."
            alerts = {"preferred_date": args[1]} if len(args) >= 2 else {}
            if len(args) == 3:
                alerts["any_date"] = False
            return self.change_movie("first" if cmd == "/movie" else "add", film, **alerts)
        if cmd == "/removemovie":
            slug = catalog.slug_for(arg)
            return self.change_movie("remove", Film(slug, catalog.MOVIE_URL + slug))
        s = self.base.with_preferences(self.db.preferences())
        if cmd in ("/start", "/help"):
            return HELP
        if cmd == "/test":
            return f"Telegram delivery works. Alerts are {'on' if s.telegram_enabled else 'off'}."
        if cmd == "/settings":
            return (f"Tracking {len(self.watched())} movies • /watchlist\nEvery {s.check_minutes} min\n"
                    f"Branches: {', '.join(s.known_branches)}\nPriority: {s.primary_keyword}\n"
                    f"Telegram alerts: {'on' if s.telegram_enabled else 'off'}\n"
                    f"Email recipients: {len(self.db.list_recipients())}")
        if cmd in ("/check", "/status"):
            if cmd == "/check" and self.check() is None:
                return "A check is already running. Use /status in a moment."
            movies = self.db.movie_statuses(self.watched())
            if not movies:
                return "Your watchlist is empty. Use /movies to track a film."
            blocks = []
            for movie in movies:
                lines = [movie["title"]]
                if not movie["last_checked"]:
                    lines.append("Waiting for the first check.")
                elif not movie["last_check_ok"]:
                    lines.append("Check failed. Availability unknown.")
                else:
                    checked = datetime.fromisoformat(movie["last_checked"]).astimezone(ZoneInfo(s.timezone))
                    lines.append(f"Checked {checked:%d %b %Y, %H:%M:%S} ({s.timezone})")
                for group in movie["alert_groups"]:
                    day = group["preferred_date"]
                    lines.append(f"Preferred date · {day} (Dhaka)" if day else "Any date")
                    if day and day < catalog.dhaka_today():
                        lines.append("Date passed")
                        continue
                    for b in group["branches"]:
                        lines.append(f"{b['branch']} — {b['status']}")
                        if b["booking_url"]:
                            lines.append(b["booking_url"])
                blocks.append("\n".join(lines))
            return "\n\n".join(blocks)
        if cmd == "/emails":
            return "\n".join(self.db.list_recipients()) or "No email recipients."
        if cmd in ("/addemail", "/removeemail"):
            if not EMAIL_RE.fullmatch(arg):
                return "Enter a valid email address."
            if cmd == "/addemail":
                self.db.add_recipient(arg)
                return "Recipient saved." if s.smtp_configured else "Recipient saved. Configure SMTP on the server."
            self.db.remove_recipient(arg)
            return "Recipient removed."
        if cmd == "/interval":
            if not arg.isdecimal() or not 1 <= int(arg) <= 1440:
                return "Use /interval with a whole number from 1 to 1440."
            changes = {"check_minutes": int(arg)}
        elif cmd == "/alerts":
            if arg.lower() not in ("on", "off"):
                return "Use /alerts on or /alerts off."
            changes = {"telegram_alerts": arg.lower() == "on"}
        elif cmd == "/primary":
            if arg.lower() not in [n.lower() for n in s.known_branches]:
                return "Choose a watched branch from /settings."
            changes = {"primary_keyword": arg.lower()}
        elif cmd == "/branches":
            choices = branch_names(self.base)
            if not arg:
                return "Choose names separated by commas with /branches\n" + "\n".join(choices)
            names = {n.casefold(): n for n in choices}
            selected = list(dict.fromkeys(n.strip().casefold() for n in arg.split(",")))
            if not all(n in names for n in selected):
                return "Unknown branch. Use /branches to see available names."
            branches = [names[n] for n in selected]
            primary = next((n for n in branches if s.primary_keyword in n.lower()), branches[0])
            changes = {"known_branches": branches, "primary_keyword": primary.lower()}
        elif cmd == "/reset":
            changes = {}
        else:
            return "Use /help for commands."
        if not self.configure(changes):
            return "A check is running. Please retry this command in a moment."
        return "Saved.\n" + self.command("/settings", "")
