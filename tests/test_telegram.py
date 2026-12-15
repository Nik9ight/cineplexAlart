"""Offline Telegram tests. Never use developer credentials or contact Telegram."""
import json
import logging
import time
from dataclasses import replace
from threading import Event

import httpx
import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient

from app import main, telegram
from app.config import load_settings
from app.db import Database
from app.monitor import run_check
from app.scraper import BranchResult, ScanResult


@pytest.fixture
def config(monkeypatch, tmp_path):
    s = replace(load_settings(), telegram_bot_token="123:fake-secret", telegram_admin_id=123456,
                check_minutes=1, known_branches=["Bashundhara City", "SKS Tower"],
                primary_keyword="bashundhara", admin_token="test-admin")
    db = Database(str(tmp_path / "telegram.db"))
    db.init()
    monkeypatch.setattr(main, "db", db)
    monkeypatch.setattr(main, "settings", s)
    scheduler = BackgroundScheduler()
    scheduler.add_job(main.job, "interval", minutes=1, id="check", next_run_time=None)
    monkeypatch.setattr(main, "scheduler", scheduler)
    return s, db


def message(text, user=123456):
    return {"from": {"id": user}, "chat": {"type": "private", "id": user},
            "text": text, "date": int(time.time())}


def live(s):
    return ScanResult(True, None, s.movie_url, [
        BranchResult("SKS Tower", "LIVE", False, "https://example.org/sks", "16:00"),
        BranchResult("Bashundhara City", "LIVE", True, "https://example.org/bsc", "18:00"),
    ])


def test_access_control_and_setup(config, monkeypatch):
    s, db = config
    replies = []
    monkeypatch.setattr(telegram, "send_message", lambda token, uid, text: replies.append((uid, text)))
    bot = telegram.Bot(s, db, main.job, main.configure)
    bot.handle(message("/addemail spy@example.com", user=99))
    bot.handle(dict(message("/settings"), chat={"id": 123456, "type": "group"}))
    bot.handle(dict(message("/status"), chat={"id": 9999, "type": "private"}))
    bot.handle(dict(message("/interval 20"), date=1))
    assert not replies and not db.list_recipients() and db.preferences() == {}
    setup = telegram.Bot(replace(s, telegram_admin_id=None), db, main.job, main.configure)
    setup.handle(message("/interval 2"))
    setup.handle(message("/id", user=99))
    assert replies == [(99, "Your Telegram user ID is 99.")]
    assert db.preferences() == {}


def test_commands_persist_and_reschedule(config, monkeypatch):
    s, db = config
    bot = telegram.Bot(s, db, main.job, main.configure)
    replies = []
    monkeypatch.setattr(telegram, "send_message", lambda token, uid, text: replies.append(text))
    bot.handle(message("/interval 8"))
    assert main.scheduler.get_job("check").trigger.interval.total_seconds() == 480
    bot.handle(message("/interval 0"))
    bot.handle(message("/alerts off"))
    assert db.preferences() == {"check_minutes": 8, "telegram_alerts": False}
    bot.handle(message("/addemail Me@example.org"))
    bot.handle(message("/emails"))
    assert replies[-1] == "me@example.org"
    bot.handle(message("/removeemail me@example.org"))
    assert not db.list_recipients()
    assert not s.with_preferences(Database(db.path).preferences()).telegram_enabled
    bot.handle(message("/reset"))
    assert db.preferences() == {}
    assert main.scheduler.get_job("check").trigger.interval.total_seconds() == 60
    assert s.telegram_bot_token not in str(replies)


def test_movie_and_branch_changes(config, monkeypatch):
    s, db = config
    bot = telegram.Bot(s, db, main.job, main.configure)
    db.save_scan(live(s).branches, True, "old-poster", s.movie_url)
    db.log_check(True)
    db.record_notification(s.movie_key, "SKS Tower", "x@example.com", "old-url", True)

    def catalog(url, **kwargs):
        if url.endswith("/venues"):
            data = [{"isActive": True, "name": {"en": name}} for name in
                    ("SKS Tower, Mohakhali", "Bashundhara City Shopping Mall, Panthapath")]
        else:
            assert url.endswith("/movies/my-film")
            data = {"slug": "my-film", "title": {"en": "My Film"}}
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", catalog)
    with pytest.raises(ValueError):
        bot.command("/movie", "https://example.org/movies/bad")
    assert "Unknown" in bot.command("/branches", "Unknown")
    assert db.preferences() == {}
    bot.command("/movie", "https://starcineplex.com/movies/my-film")
    assert not db.list_branches() and not db.last_check() and not db.get_meta("poster_url")
    assert db.already_sent(s.movie_key, "SKS Tower", "x@example.com")
    bot.command("/branches", "SKS Tower, Bashundhara City")
    bot.command("/primary", "SKS Tower")
    current = s.with_preferences(db.preferences())
    assert current.primary_keyword == "sks tower"
    assert current.movie_key == "my-film" and current.movie_tokens == ["my", "film"]
    assert main.status()["movie"]["title"] == "My Film"


def test_independent_deliveries_and_retry(config, monkeypatch):
    s, db = config
    db.add_recipient("one@example.org")
    emails, attempts = [], []

    def deliver(token, uid, text):
        attempts.append((uid, text))
        if len(attempts) == 1:
            raise RuntimeError(token)

    monkeypatch.setattr(telegram, "send_message", deliver)
    for _ in range(3):
        run_check(db, s, live, lambda cfg, to, branches: emails.append(to))
    assert emails == ["one@example.org"]
    assert len(attempts) == 2 and attempts[0][0] == s.telegram_admin_id
    alert = attempts[1][1]
    assert alert.index("Bashundhara City") < alert.index("SKS Tower")
    assert "https://example.org/bsc" in alert and "18:00" in alert
    assert s.telegram_bot_token not in str(db.list_notifications())
    public = json.dumps(main.status())
    assert "Telegram" in public and str(s.telegram_admin_id) not in public
    assert s.telegram_bot_token not in public


def test_telegram_only_and_muting(config, monkeypatch):
    s, db = config
    calls = []
    monkeypatch.setattr(telegram, "send_message", lambda *args: calls.append(args))
    for disabled in (replace(s, telegram_alerts=False), replace(s, telegram_admin_id=None)):
        assert run_check(db, disabled, live)["sent"] == 0
    assert run_check(db, s, live)["sent"] == 1
    assert run_check(Database(db.path), s, live)["sent"] == 0
    assert len(calls) == 1


def test_polling_and_restart(config, monkeypatch):
    s, db = config
    db.save_preferences({"check_minutes": 6}, False)
    running = BackgroundScheduler()
    monkeypatch.setattr(main, "scheduler", running)
    checked = Event()
    monkeypatch.setattr(main, "run_check", lambda db, settings: checked.set() or {"ok": True})
    polled, replied = Event(), []
    release = Event()

    def api(token, method, **payload):
        assert token == s.telegram_bot_token
        if method == "sendMessage":
            replied.append(payload)
            return {}
        assert method == "getUpdates"
        if payload["offset"] == 0:
            return [{"update_id": 19, "message": message("/test")}]
        assert payload["offset"] == 20
        polled.set()
        release.wait(3)
        return []

    monkeypatch.setattr(telegram, "api", api)
    with TestClient(main.app) as client:
        try:
            assert checked.wait(2) and polled.wait(2)
            assert client.get("/api/status").json()["interval_minutes"] == 6
            assert running.get_job("check").trigger.interval.total_seconds() == 360
            assert replied[0]["chat_id"] == s.telegram_admin_id
            assert "delivery works" in replied[0]["text"]
        finally:
            release.set()


def test_api_failure_hides_token(config, monkeypatch, caplog):
    s, _ = config
    caplog.set_level(logging.INFO)

    def reject(url, **kwargs):
        logging.getLogger("httpx").info("POST %s", url)
        raise httpx.ConnectError(url)

    monkeypatch.setattr(httpx, "post", reject)
    with pytest.raises(telegram.TelegramError) as exc:
        telegram.send_message(s.telegram_bot_token, s.telegram_admin_id, "test")
    assert s.telegram_bot_token not in str(exc.value) + caplog.text


def test_command_keyboard_and_live_check(config, monkeypatch):
    s, db = config
    messages = []

    def post(url, json, timeout):
        assert url == f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage"
        assert json["chat_id"] == s.telegram_admin_id
        messages.append(json)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(messages)}})

    monkeypatch.setattr(httpx, "post", post)
    bot = telegram.Bot(s, db, lambda: run_check(db, s, live), main.configure)
    bot.handle(message("/start"))
    bot.handle(message("/check"))
    bot.handle(message("/status"))
    assert messages[0]["reply_markup"]["keyboard"][0] == ["/status", "/check"]
    assert "Tickets live" in messages[1]["text"]
    assert "https://example.org/bsc" in messages[2]["text"]
    assert messages[3]["text"] == messages[2]["text"]
    assert len(messages) == 4
