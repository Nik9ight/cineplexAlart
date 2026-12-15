"""FastAPI app + background scheduler. Run with ONE worker so checks never double up."""
import hmac
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import notifier
from .config import EMAIL_RE, load_settings
from .db import Database
from .monitor import run_check
from .telegram import Bot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
settings = load_settings()
db = Database(settings.db_path)
scheduler = BackgroundScheduler(timezone=ZoneInfo(settings.timezone))
check_lock = Lock()


def job():
    # Manual and scheduled checks share the same scan/send critical section.
    if not check_lock.acquire(blocking=False):
        return None
    try:
        return run_check(db, settings.with_preferences(db.preferences()))
    finally:
        check_lock.release()


def configure(changes: dict) -> bool:
    """Apply a bot command between checks. An empty update restores server defaults."""
    if not check_lock.acquire(blocking=False):
        return False
    try:
        previous = db.preferences()
        preferences = {**previous, **changes} if changes else {}
        before = settings.with_preferences(previous)
        after = settings.with_preferences(preferences)
        reset = any(getattr(before, key) != getattr(after, key)
                    for key in ("movie_url", "movie_title", "known_branches", "primary_keyword"))
        db.save_preferences(preferences, reset)
        if before.check_minutes != after.check_minutes:
            scheduler.reschedule_job("check", trigger="interval", minutes=after.check_minutes)
    finally:
        check_lock.release()
    if reset or (after.telegram_enabled and not before.telegram_enabled):
        scheduler.modify_job("check", next_run_time=datetime.now(ZoneInfo(after.timezone)))
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    tz = ZoneInfo(settings.timezone)
    current = settings.with_preferences(db.preferences())
    scheduler.add_job(
        job, IntervalTrigger(minutes=current.check_minutes, timezone=tz),
        id="check", max_instances=1, coalesce=True, misfire_grace_time=600,
        next_run_time=datetime.now(tz),
    )
    scheduler.start()
    bot = Bot(settings, db, job, configure) if settings.telegram_bot_token else None
    if bot:
        bot.worker.start()
    try:
        yield
    finally:
        if bot:
            bot.stop.set()
            bot.worker.join()
        scheduler.shutdown(wait=True)


app = FastAPI(title="Star Cineplex Ticket Tracker", lifespan=lifespan)


def require_admin(x_admin_token: str = Header(default="")):
    if not settings.admin_token:
        raise HTTPException(403, "Admin actions are disabled: set ADMIN_TOKEN on the server.")
    if not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(401, "Wrong admin token.")


class EmailIn(BaseModel):
    email: str


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def status():
    current = settings.with_preferences(db.preferences())
    branches = db.list_branches()
    last = db.last_check()
    j = scheduler.get_job("check")
    return {
        "movie": {
            "title": current.movie_title,
            "poster_url": db.get_meta("poster_url"),
            "page_url": db.get_meta("page_url"),
            "found_on_site": db.get_meta("movie_found") == "1",
        },
        "any_live": any(b["status"] == "LIVE" for b in branches),
        "branches": branches,
        "last_checked": last["checked_at"] if last else None,
        "last_check_ok": bool(last["ok"]) if last else None,
        "last_check_message": last["message"] if last else None,
        "next_check": j.next_run_time.isoformat() if j and j.next_run_time else None,
        "interval_minutes": current.check_minutes,
        "timezone": settings.timezone,
        "recipients_count": len(db.list_recipients()),
        "smtp_configured": settings.smtp_configured,
        "telegram_enabled": current.telegram_enabled,
        "admin_enabled": bool(settings.admin_token),
        "notifications": [
            {**n, "recipient": _mask(n["recipient"])} for n in db.list_notifications()
        ],
    }


def _mask(email: str) -> str:
    if email.startswith("telegram:") and "@" not in email:
        return "Telegram"
    name, _, dom = email.partition("@")
    return (name[:2] + "***@" + dom) if name else email


@app.get("/api/recipients", dependencies=[Depends(require_admin)])
def recipients():
    return {"emails": db.list_recipients()}


@app.post("/api/recipients", dependencies=[Depends(require_admin)])
def add_recipient(body: EmailIn):
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "That does not look like an email address.")
    added = db.add_recipient(email)
    return {"added": added, "emails": db.list_recipients()}


@app.delete("/api/recipients/{email}", dependencies=[Depends(require_admin)])
def remove_recipient(email: str):
    db.remove_recipient(email)
    return {"emails": db.list_recipients()}


@app.post("/api/check-now", dependencies=[Depends(require_admin)])
def check_now():
    result = job()
    if result is None:
        raise HTTPException(409, "A check is already running.")
    return result


@app.post("/api/test-email", dependencies=[Depends(require_admin)])
def test_email(body: EmailIn):
    try:
        notifier.send_test(settings, body.email.strip())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Email failed: {e}")
    return {"sent": True}


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def index():
    return FileResponse("static/index.html")
