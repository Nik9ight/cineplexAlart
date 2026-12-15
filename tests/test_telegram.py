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
    db.record_scan(s, live(s))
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
    first, previous = db.movie_statuses(s.watched(db.preferences()))
    assert not first["branches"] and not first["last_checked"] and not first["poster_url"]
    assert previous["title"] == s.movie_title and previous["any_live"]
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


def catalog_entry(n):
    return {"title": {"en": f"Film {n}", "bn": f"ছবি {n}"}, "slug": f"film-{n}",
            "releaseDate": "2026-12-18", "isNowShowing": n % 2 == 0, "isUpcoming": n % 2 == 1}


def mock_catalog(url, **kwargs):
    request = httpx.Request("GET", url)
    if url.endswith("/movies"):
        assert kwargs["params"]["listing"] == "active"
        data = [catalog_entry(i) for i in range(1, 8)] + [catalog_entry(1), {"slug": "bad"}]
    else:
        data = catalog_entry(int(url.rsplit("-", 1)[1]))
    return httpx.Response(200, json=data, request=request)


def callback(data, uid=123456):
    return {"id": "tap", "from": {"id": uid}, "data": data,
            "message": {"message_id": 44, "chat": {"type": "private", "id": uid}}}


def test_addmovie_with_date_updates_existing_alert_in_place(config, monkeypatch):
    s, db = config
    monkeypatch.setattr(httpx, "get", mock_catalog)
    bot = telegram.Bot(s, db, main.job, main.configure)
    bot.command("/addmovie", "film-1")
    bot.command("/addmovie", "film-2")
    keys = [m.movie_key for m in bot.watched()]
    db.record_notification("film-1", "SKS Tower", "telegram:123456", "url", True)
    reply = bot.command("/addmovie", "film-1 2099-01-02")
    assert "Any date" in reply and "2099-01-02" in reply
    assert [m.movie_key for m in bot.watched()] == keys
    assert bot.watched()[1].alert_dates == [None, "2099-01-02"]
    assert bot.watched()[2].alert_dates == [None]
    assert db.already_sent("film-1", "SKS Tower", "telegram:123456")
    assert "Already tracking" in bot.command("/addmovie", "film-1")
    assert bot.watched()[1].alert_dates == [None, "2099-01-02"]


def test_private_date_commands(config, monkeypatch):
    s, db = config
    monkeypatch.setattr(httpx, "get", mock_catalog)
    monkeypatch.setattr(telegram.catalog, "dhaka_today", lambda: "2026-12-15")
    bot = telegram.Bot(s, db, main.job, main.configure)
    assert "2026-12-17" in bot.command("/addmovie", "film-1 2026-12-17")
    assert "2026-12-17" in bot.command("/watchlist", "").text
    assert bot.watched()[1].alert_dates == [None, "2026-12-17"]
    bot.handle(message("/anydate film-1 off", user=123))
    assert bot.watched()[1].any_date
    bot.command("/anydate", "film-1 off")
    assert bot.watched()[1].alert_dates == ["2026-12-17"]
    bot.handle(message("/date film-1 any", user=123))
    assert bot.watched()[1].preferred_date == "2026-12-17"
    assert "future" in bot.command("/date", "film-1 2026-12-14")
    assert "2026-12-18" in bot.command("/date", "film-1 2026-12-18")
    assert "2026-12-18" in bot.command("/status", "")
    bot.command("/movie", "film-1")
    bot.command("/addmovie", "film-2")
    restarted = telegram.Bot(s, Database(db.path), main.job, main.configure)
    assert [m.preferred_date for m in restarted.watched()] == ["2026-12-18", None, None]
    assert not restarted.watched()[0].any_date
    assert "Any date" in restarted.command("/anydate", "film-1 on")
    assert restarted.watched()[0].alert_dates == [None, "2026-12-18"]
    assert "Any date" in restarted.command("/date", "film-1 any")
    assert restarted.watched()[0].preferred_date is None
    assert "Select a preferred" in restarted.command("/anydate", "film-1 off")
    restarted.command("/addmovie", "film-3 2026-12-18 only")
    assert restarted.watched()[-1].alert_dates == ["2026-12-18"]


def test_browse_search_and_paging(config, monkeypatch):
    s, db = config
    calls = []
    monkeypatch.setattr(httpx, "get", mock_catalog)
    monkeypatch.setattr(telegram, "api", lambda token, method, **kwargs: calls.append((method, kwargs)))
    bot = telegram.Bot(s, db, main.job, main.configure)
    bot.handle(message("/movies"))
    method, first = calls.pop()
    assert method == "sendMessage" and "7 films" in first["text"]
    assert "18 Dec 2026" in first["text"] and "Coming soon" in first["text"]
    buttons = first["reply_markup"]["inline_keyboard"]
    assert buttons[0][1]["url"] == "https://starcineplex.com/movies/film-1"
    assert len(buttons[0][0]["callback_data"].encode()) <= 64
    bot.callback(callback(buttons[-1][0]["callback_data"]))
    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageText"]
    assert "Film 7" in calls[-1][1]["text"] and "2/2" in calls[-1][1]["text"]
    assert "Film 2" not in bot.command("/upcoming", "").text
    assert "Film 1" not in bot.command("/nowshowing", "").text
    assert "Film 3" in bot.command("/search", "fILm 3").text
    assert "Film 5" in bot.command("/search", "ছবি 5").text
    assert "No movies" in bot.command("/search", "missing")
    assert "Enter" in bot.command("/search", "")
    assert not db.preferences()


def test_callback_owner_only_and_persistent_watchlist(config, monkeypatch):
    s, db = config
    calls = []
    monkeypatch.setattr(httpx, "get", mock_catalog)
    monkeypatch.setattr(telegram, "api", lambda token, method, **kwargs: calls.append((method, kwargs)))
    bot = telegram.Bot(s, db, main.job, main.configure)
    button = bot.command("/movies", "").buttons[0][0]["callback_data"]
    bot.callback(callback(button, uid=777))
    group = callback(button)
    group["message"]["chat"]["type"] = "group"
    bot.callback(group)
    assert not calls and not db.preferences()
    bot.callback(callback(button))
    assert "Remove" in calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["text"]
    bot.callback(callback(button))
    assert [m.movie_title for m in bot.watched()] == [s.movie_title, "Film 1"]
    assert "Already tracking" in bot.command("/addmovie", "film-1")
    restarted = telegram.Bot(s, Database(db.path), main.job, main.configure)
    restarted.callback(callback(button))
    assert "expired" in calls[-1][1]["text"]
    menu = restarted.command("/watchlist", "")
    assert s.movie_title in menu.text and "Film 1" in menu.text
    restarted.callback(callback(menu.buttons[1][0]["callback_data"]))
    assert [m.movie_title for m in restarted.watched()] == [s.movie_title]
    restarted.command("/removemovie", s.movie_url)
    assert restarted.watched() == [] and main.status()["movies"] == []
    assert main.job()["sent"] == 0
    assert "empty" in restarted.command("/status", "")
    restarted.command("/reset", "")
    assert restarted.watched() == [s]


def test_multifilm_scans_isolate_alerts_failures_and_restarts(config, monkeypatch):
    s, db = config
    db.add_recipient("one@example.org")
    monkeypatch.setattr(httpx, "get", mock_catalog)
    bot = telegram.Bot(s, db, main.job, main.configure)
    bot.command("/addmovie", "film-1")
    bot.command("/addmovie", "film-2")
    delivered = []
    monkeypatch.setattr(telegram, "send_alert", lambda cfg, branches: delivered.append(("bot", cfg.movie_key)))

    def sample(cfg):
        if cfg.movie_key == "film-2":
            raise ConnectionError("unavailable")
        return ScanResult(True, None, cfg.movie_url, [
            BranchResult("SKS Tower", "LIVE", False, cfg.movie_url + "/seats")
        ])

    def check(database, cfg):
        return run_check(database, cfg, sample, lambda s, to, branches: delivered.append(("mail", s.movie_key)))

    monkeypatch.setattr(main, "run_check", check)
    result = main.job()
    assert not result["ok"] and result["sent"] == 4
    movies = main.status()["movies"]
    assert [m["last_check_ok"] for m in movies] == [True, True, False]
    assert movies[0]["branches"][0]["booking_url"] != movies[1]["branches"][0]["booking_url"]
    assert not movies[2]["branches"]
    assert "Film 2\nCheck failed" in bot.command("/status", "")
    bot.command("/removemovie", "film-1")
    bot.command("/addmovie", "film-1")
    monkeypatch.setattr(main, "db", Database(db.path))
    assert main.job()["sent"] == 0
    assert sorted(delivered) == sorted((channel, key) for channel in ("mail", "bot")
                                      for key in (s.movie_key, "film-1"))


def test_long_status_keeps_every_film(config, monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, "api", lambda token, method, **kwargs: calls.append(kwargs["text"]))
    text = "\n\n".join(f"Movie {i}\n" + "x" * 200 for i in range(32))
    telegram.send_message("fake", 123456, text)
    assert len(calls) > 1 and max(map(len, calls)) <= 4096
    assert "\n\n".join(calls) == text


def test_previous_single_movie_preferences_keep_notification_key(config, monkeypatch):
    s, db = config
    db.save_preferences({"movie_title": "Previous Title",
                         "movie_url": "https://starcineplex.com/movies/film-1"}, False)
    db.record_notification("previous-title", "SKS Tower", "one@example.org", "old-url", True)
    monkeypatch.setattr(httpx, "get", mock_catalog)
    bot = telegram.Bot(s, db, main.job, main.configure)
    assert bot.watched()[0].movie_title == "Previous Title"
    bot.command("/addmovie", "film-2")
    bot.command("/removemovie", "film-1")
    bot.command("/addmovie", "film-1")
    assert db.already_sent(bot.watched()[1].movie_key, "SKS Tower", "one@example.org")
