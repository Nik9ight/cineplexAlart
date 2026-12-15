from dataclasses import replace
from datetime import datetime, timedelta
from threading import Event
from zoneinfo import ZoneInfo

import httpx
import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient

from app import main, notifier, telegram
from app.config import load_settings
from app.db import Database
from app.monitor import run_check
from app.scraper import scan


def test_default_schedule_and_manual_overlap(monkeypatch, tmp_path):
    monkeypatch.delenv("CHECK_EVERY_MINUTES", raising=False)
    settings = replace(load_settings(), admin_token="test-token", telegram_bot_token="")
    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(main, "db", Database(str(tmp_path / "tracker.db")))
    monkeypatch.setattr(main, "scheduler", BackgroundScheduler())
    started, release = Event(), Event()

    def check(db, settings):
        started.set()
        release.wait(5)
        return {"ok": True}

    monkeypatch.setattr(main, "run_check", check)
    with TestClient(main.app) as client:
        try:
            assert started.wait(3)
            assert main.scheduler.get_job("check").trigger.interval == timedelta(minutes=1)
            assert client.get("/api/status").json()["interval_minutes"] == 1
            response = client.post("/api/check-now", headers={"X-Admin-Token": "test-token"})
            assert response.status_code == 409
        finally:
            release.set()
    assert not main.check_lock.locked()


def test_custom_schedule(monkeypatch):
    monkeypatch.setenv("CHECK_EVERY_MINUTES", "5")
    assert load_settings().check_minutes == 5
    monkeypatch.setenv("CHECK_EVERY_MINUTES", "0")
    with pytest.raises(ValueError, match="CHECK_EVERY_MINUTES"):
        load_settings()


SETTINGS = replace(
    load_settings(), telegram_bot_token="", movie_url="https://starcineplex.com/movies/avengers-doomsday",
    movie_tokens=["avengers", "doomsday"], known_branches=["SKS Tower", "Bashundhara City"],
    primary_keyword="bashundhara",
)


def show(**changes):
    tomorrow = datetime.now(ZoneInfo("Asia/Dhaka")).date() + timedelta(days=1)
    return {
        "id": "show-1", "movieId": "movie", "venueId": "venue",
        "date": tomorrow.isoformat(), "time": "16:00", "status": "Selling",
        "availableSeats": 20, "onlineSeats": 30, "sharedSeats": 0,
        "effectiveSalesChannel": "Both", "effectiveOnlineSalesCutoffMinutes": 60,
        **changes,
    }


def storefront(shows, seat_status=200, settings=SETTINGS):
    def respond(request):
        if request.url.path == "/catalog/api/movies/avengers-doomsday":
            return httpx.Response(200, json={
                "id": "movie", "slug": "avengers-doomsday", "title": {"en": "Avengers: Doomsday"},
            })
        if request.url.path == "/inventory/api/shows":
            assert request.url.params["movieId"] == "movie"
            return httpx.Response(200, json=shows)
        if request.url.path == "/catalog/api/venues":
            return httpx.Response(200, json=[{
                "id": "venue", "isActive": True,
                "name": {"en": "Bashundhara City Shopping Mall, Panthapath"},
            }])
        if request.url.path == "/shows/broken/seats":
            return httpx.Response(404)
        if request.url.path == "/shows/redirect/seats":
            return httpx.Response(302, headers={"Location": "/login"})
        if request.url.path == "/login":
            return httpx.Response(403)
        assert request.url.path in {"/shows/show-1/seats", "/shows/show-2/seats"}
        return httpx.Response(seat_status)

    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        return scan(settings, client)


def test_preferred_date_filters_before_link_selection():
    earlier = show(id="must-not-fetch")
    day = (datetime.now(ZoneInfo("Asia/Dhaka")).date() + timedelta(days=3)).isoformat()
    selected = replace(SETTINGS, preferred_date=day, any_date=False, timezone="America/New_York")
    assert not storefront([earlier], settings=selected).branches[0].booking_url
    target = show(date=day)
    branch = storefront([earlier, target], seat_status=403, settings=selected).branches[0]
    assert branch.status == "LIVE" and day in branch.detail
    assert branch.booking_url.endswith("/shows/show-1/seats")
    sold_out = show(date=day, availableSeats=0)
    assert not storefront([earlier, sold_out], settings=selected).branches[0].booking_url


def test_both_alerts_use_their_own_show_and_history(tmp_path):
    db = Database(str(tmp_path / "both.db"))
    db.init()
    db.add_recipient("user@example.org")
    day = "2099-01-02"
    settings = replace(SETTINGS, preferred_date=day)
    shows = [show(date="2099-01-01")]
    sent = []

    def deliver(movie, recipient, branches):
        sent.append((movie.preferred_date, branches[0].booking_url, notifier.build_message(
            movie, recipient, branches)["Subject"]))

    def check():
        return run_check(db, settings, lambda s: storefront(shows, settings=s), deliver)["sent"]

    assert check() == 1
    groups = db.movie_statuses([settings])[0]["alert_groups"]
    assert [g["branches"][0]["status"] for g in groups] == ["LIVE", "NOT_LIVE"]
    shows.append(show(id="show-2", date=day))
    assert check() == 1
    assert check() == 0
    assert sent[0][0] is None and "show-1" in sent[0][1] and "Any date" in sent[0][2]
    assert sent[1][0] == day and "show-2" in sent[1][1] and "Preferred date" in sent[1][2]


def test_matching_show_sends_two_messages_and_retries_only_failed_alert(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "same.db"))
    db.init()
    day = "2099-01-01"
    settings = replace(SETTINGS, preferred_date=day, telegram_bot_token="test",
                       telegram_admin_id=123456, telegram_alerts=True)
    messages = []

    def deliver(token, uid, text):
        messages.append(text)
        if len(messages) == 2:
            raise telegram.TelegramError("Temporary failure")

    monkeypatch.setattr(telegram, "send_message", deliver)
    for count in (1, 1, 0):
        result = run_check(db, settings, lambda s: storefront([show(date=day)], 403, s))
        assert result["sent"] == count
    assert "Any date" in messages[0]
    assert "Preferred date" in messages[1] and day in messages[1]
    assert messages[1] == messages[2]
    assert db.sent_count() == 2


def test_old_alerts_and_each_date_remain_deduplicated(tmp_path):
    db = Database(str(tmp_path / "existing.db"))
    with db.conn() as c:
        c.executescript("""
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY, movie_key TEXT, branch TEXT, recipient TEXT,
                booking_url TEXT, ok INTEGER, error TEXT, sent_at TEXT);
            CREATE UNIQUE INDEX uniq_sent ON notifications(movie_key,branch,recipient) WHERE ok=1;
        """)
        c.execute("INSERT INTO notifications(movie_key,branch,recipient,ok) VALUES(?,?,?,1)",
                  (SETTINGS.movie_key, "Bashundhara City", "user@example.org"))
    db.init()
    db.add_recipient("user@example.org")
    sent = []
    def deliver(movie, recipient, branches):
        sent.append(movie.preferred_date)

    for day in (None, "2099-01-01", "2099-01-02", "2099-01-01", None):
        db.init()
        movie = replace(SETTINGS, preferred_date=day, any_date=day is None)
        run_check(db, movie, lambda s: storefront([show(date=day or "2099-01-01")], settings=s), deliver)
    assert sent == ["2099-01-01", "2099-01-02"]
    assert db.sent_count() == 3


@pytest.mark.parametrize("changes", [
    {"status": "Cancelled"}, {"status": "Scheduled"}, {"movieId": "wrong"},
    {"date": "2000-01-01"}, {"effectiveOnlineSalesCutoffMinutes": 3000},
    {"availableSeats": 0}, {"onlineSeats": 0}, {"effectiveSalesChannel": "Counter"},
    {"venueId": "unknown"},
])
def test_unbookable_show_never_triggers_alert(changes):
    result = storefront([show(id="must-not-fetch", **changes)])
    assert all(b.status != "LIVE" and b.booking_url is None for b in result.branches)


@pytest.mark.parametrize("status", [404, 503])
def test_seat_link_required(status):
    result = storefront([show()], seat_status=status)
    assert result.branches[0].status == "NOT_LIVE"
    assert result.branches[0].booking_url is None


def test_forbidden_seat_page_still_alerts_once_for_confirmed_sales(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "tracker.db"))
    db.init()
    db.add_recipient("test@example.org")
    settings = replace(SETTINGS, telegram_bot_token="dummy", telegram_admin_id=123456,
                       telegram_alerts=True, smtp_user="")
    messages = []
    monkeypatch.setattr(telegram, "send_message", lambda token, uid, text: messages.append(text))
    result = storefront([show()], seat_status=403)
    for _ in range(2):
        run_check(db, settings, lambda s: result)
    assert len(messages) == 1
    assert "Seat page unverified (HTTP 403)" in messages[0]
    assert "https://starcineplex.com/shows/show-1/seats" in messages[0]
    assert len(db.list_notifications()) == 1  # SMTP is disabled
    assert db.already_sent(settings.movie_key, "Bashundhara City", "telegram:123456")
    email = notifier.build_message(settings, "test@example.org", result.branches[:1])
    assert "HTTP 403" in email.get_body(preferencelist=("plain",)).get_content()
    assert "HTTP 403" in email.get_body(preferencelist=("html",)).get_content()


def test_forbidden_seat_page_does_not_override_inventory():
    result = storefront([show(availableSeats=0), show(status="Scheduled")], seat_status=403)
    assert all(b.status != "LIVE" for b in result.branches)


def test_forbidden_redirect_is_not_a_valid_seat_link():
    result = storefront([show(id="redirect")])
    assert result.branches[0].status == "NOT_LIVE"


def test_earliest_link_broken_uses_next_show():
    result = storefront([show(), show(id="broken", time="13:00")])
    assert result.branches[0].booking_url == "https://starcineplex.com/shows/show-1/seats"


def test_alert_on_first_live_check_survives_restart(tmp_path):
    path = str(tmp_path / "tracker.db")
    db = Database(path)
    db.init()
    db.add_recipient("a@example.com")
    sent = []

    def send(settings, recipient, branches):
        sent.append((recipient, branches[0].name, branches[0].booking_url))

    run_check(db, SETTINGS, lambda s: storefront([]), send)
    assert not sent
    run_check(db, SETTINGS, lambda s: storefront([show()]), send)
    assert sent == [("a@example.com", "Bashundhara City", "https://starcineplex.com/shows/show-1/seats")]
    reopened = Database(path)
    reopened.init()
    run_check(reopened, SETTINGS, lambda s: storefront([show()]), send)
    assert len(sent) == 1
