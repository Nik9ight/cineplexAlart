"""Telegram Bot API transport and private, owner-only tracker commands."""
import logging
import re
import time
from datetime import datetime
from threading import Event, Thread
from zoneinfo import ZoneInfo

import httpx

from .config import EMAIL_RE, Settings
from .db import Database
from .scraper import STOREFRONT

log = logging.getLogger(__name__)
# HTTPX logs request URLs at INFO. Telegram puts the credential in the path.
logging.getLogger("httpx").addFilter(lambda record: "api.telegram.org/bot" not in record.getMessage())

HELP = """Star Cineplex tracker
/status — latest check and booking links
/check — check now
/settings — current preferences
/movie avengers-doomsday — track a film by slug or official URL
/branches — list available branches
/branches Bashundhara City, SKS Tower — replace watched branches
/primary SKS Tower — prioritize a watched branch
/interval 1 — minutes between checks (1–1440)
/alerts on or /alerts off — Telegram alerts
/test — test Telegram delivery
/emails — list email recipients
/addemail name@example.com
/removeemail name@example.com
/reset — restore server defaults for tracking and alerts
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


def send_message(token: str, chat_id: int, text: str):
    options = {}
    if text == HELP:
        options["reply_markup"] = {
            "keyboard": [["/status", "/check"], ["/settings", "/branches"], ["/test", "/help"]],
            "resize_keyboard": True,
        }
    api(token, "sendMessage", chat_id=chat_id, text=text[:4096],
        link_preview_options={"is_disabled": True}, **options)


def send_alert(s: Settings, branches):
    lines = [f"🎟 Tickets live • {s.movie_title}"]
    for b in branches:
        label = " ★" if b.is_primary else ""
        lines.append(f"{b.name}{label}\n{b.detail}\n{b.booking_url}")
    send_message(s.telegram_bot_token, s.telegram_admin_id, "\n\n".join(lines))


def movie_preferences(arg: str) -> dict:
    match = re.fullmatch(r"(?:https://(?:www\.)?starcineplex\.com/movies/)?([a-z0-9-]{1,150})/?", arg)
    if not match:
        raise ValueError("Use /movie followed by the official movie URL or slug.")
    slug = match[1]
    movie = httpx.get(f"{STOREFRONT}/catalog/api/movies/{slug}", timeout=8).raise_for_status().json()
    title = movie["title"]["en"].strip()
    if movie["slug"] != slug or not re.search("[A-Za-z0-9]", title):
        raise ValueError("Could not verify that movie.")
    return {"movie_title": title, "movie_url": f"https://starcineplex.com/movies/{slug}"}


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

    def poll(self):
        offset = 0
        while not self.stop.is_set():
            try:
                updates = api(self.base.telegram_bot_token, "getUpdates", offset=offset,
                              timeout=10, allowed_updates=["message"])
                for update in updates:
                    if self.stop.is_set():
                        return
                    offset = update["update_id"] + 1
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

    def command(self, cmd: str, arg: str) -> str:
        s = self.base.with_preferences(self.db.preferences())
        if cmd in ("/start", "/help"):
            return HELP
        if cmd == "/test":
            return f"Telegram delivery works for {s.movie_title}. Alerts are {'on' if s.telegram_enabled else 'off'}."
        if cmd == "/settings":
            return (f"{s.movie_title}\n{s.movie_url}\nEvery {s.check_minutes} min\n"
                    f"Branches: {', '.join(s.known_branches)}\nPriority: {s.primary_keyword}\n"
                    f"Telegram alerts: {'on' if s.telegram_enabled else 'off'}\n"
                    f"Email recipients: {len(self.db.list_recipients())}")
        if cmd in ("/check", "/status"):
            if cmd == "/check" and self.check() is None:
                return "A check is already running. Use /status in a moment."
            last = self.db.last_check()
            if not last:
                return "Waiting for the first check."
            if not last["ok"]:
                return "The last check failed. Availability is unknown."
            checked = datetime.fromisoformat(last["checked_at"]).astimezone(ZoneInfo(s.timezone))
            lines = [s.movie_title, f"Checked {checked:%d %b %Y, %H:%M:%S} ({s.timezone})"]
            for b in self.db.list_branches():
                lines.append(f"{b['branch']} — {b['status']}")
                if b["status"] == "LIVE":
                    lines.append(b["booking_url"])
            return "\n".join(lines)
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
        elif cmd == "/movie":
            changes = movie_preferences(arg)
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
