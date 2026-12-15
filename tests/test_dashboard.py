"""Dashboard integration tests with a local database and no background workers."""
from dataclasses import replace
from unittest.mock import Mock

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient

from app import catalog, main, telegram
from app.db import Database


@pytest.fixture
def client(monkeypatch, tmp_path):
    settings = replace(
        main.settings, admin_token="control", telegram_bot_token="fake", telegram_admin_id=123456,
        telegram_alerts=True, check_minutes=1, known_branches=["SKS Tower", "Bashundhara City"],
        primary_keyword="bashundhara", movie_title="Original", movie_key="original",
        movie_url=catalog.MOVIE_URL + "original-film",
    )
    db = Database(str(tmp_path / "tracker.db"))
    db.init()
    scheduler = BackgroundScheduler()
    scheduler.add_job(main.job, "interval", minutes=1, id="check", next_run_time=None)
    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(main, "db", db)
    monkeypatch.setattr(main, "scheduler", scheduler)
    # Skip the lifespan so tests never start polling Telegram or checking shows.
    session = TestClient(main.app, headers={"X-Admin-Token": "control"})
    yield session
    session.close()


@pytest.mark.parametrize("method,path", [
    ("GET", "catalog"), ("POST", "movies/test"), ("DELETE", "movies/original"),
    ("PUT", "movies/original/date"),
    ("GET", "branches"), ("PUT", "settings"), ("POST", "test-telegram"),
])
def test_admin_required(client, method, path, monkeypatch):
    client.headers.clear()
    url = "/api/admin/" + path
    assert client.request(method, url, json={"check_minutes": 2}).status_code == 401
    monkeypatch.setattr(main, "settings", replace(main.settings, admin_token=""))
    assert client.request(method, url, json={"check_minutes": 2}).status_code == 403
    assert not main.db.preferences()


def test_catalog_and_legacy_movie_keys(client, monkeypatch):
    film = catalog.Film("New Film", catalog.MOVIE_URL + "new-film", "Coming soon")
    monkeypatch.setattr(catalog, "listings", lambda *args: [film])
    monkeypatch.setattr(catalog, "lookup", lambda slug: film)
    assert client.get("/api/admin/catalog").json()[0]["slug"] == "new-film"
    main.db.record_notification("original", "SKS Tower", "telegram:123456", "url", True)
    assert client.post("/api/admin/movies/new-film").is_success
    assert client.post("/api/admin/movies/new-film").status_code == 409
    assert client.delete("/api/admin/movies/original").is_success
    assert client.delete("/api/admin/movies/original").status_code == 409
    status = client.get("/api/status").json()
    assert [m["movie_key"] for m in status["movies"]] == ["new-film"]
    assert status["alerts_sent"] == 1
    assert main.db.already_sent("original", "SKS Tower", "telegram:123456")
    assert client.delete("/api/admin/movies/new-film").is_success
    assert client.get("/api/status").json()["movies"] == []


def test_add_date_to_already_tracked_movie(client, monkeypatch):
    film = catalog.Film("Original", main.settings.movie_url)
    monkeypatch.setattr(catalog, "lookup", lambda slug: film)
    db = main.db
    db.record_notification("original", "SKS Tower", "telegram:123456", "url", True)
    db.record_scan(main.settings)
    url = "/api/admin/movies/original-film"
    assert client.post(url, json={"preferred_date": "2099-01-01"}).is_success
    movies = client.get("/api/status").json()["movies"]
    assert [m["movie_key"] for m in movies] == ["original"]
    assert movies[0]["any_date"] and movies[0]["preferred_date"] == "2099-01-01"
    assert movies[0]["last_checked"] is None
    assert db.already_sent("original", "SKS Tower", "telegram:123456")
    assert not db.already_sent("original", "SKS Tower", "telegram:123456", "2099-01-01")
    assert client.post(url, json={"preferred_date": None}).status_code == 409
    assert client.post(url, json={"preferred_date": "2000-01-01"}).status_code == 409
    assert db.preferences()["watchlist"][0]["preferred_date"] == "2099-01-01"


def test_movie_date_edit_is_isolated_and_clears_stale_results(client, monkeypatch):
    film = catalog.Film("New Film", catalog.MOVIE_URL + "new-film")
    monkeypatch.setattr(catalog, "lookup", lambda slug: film)
    monkeypatch.setattr(catalog, "dhaka_today", lambda: "2026-12-15")
    url = "/api/admin/movies/new-film"
    assert client.post(url, json={"preferred_date": "2026-12-15"}).is_success
    original, new = main.settings.watched(main.db.preferences())
    assert original.preferred_date is None and new.preferred_date == "2026-12-15"
    for movie in (original, new):
        main.db.record_scan(movie)
    for day in ("2026-12-14", "2026-02-29", "20261222", "tomorrow", ""):
        assert client.put(url + "/date", json={"preferred_date": day}).status_code == 409
    assert client.put(url + "/date", json={}).status_code == 422
    assert main.db.preferences()["watchlist"][1]["preferred_date"] == "2026-12-15"
    assert client.put(url + "/date", json={"preferred_date": "2026-12-18"}).is_success
    original, new = client.get("/api/status").json()["movies"]
    assert original["last_checked"] and original["preferred_date"] is None
    assert new["last_checked"] is None and new["preferred_date"] == "2026-12-18"
    assert main.scheduler.get_job("check").next_run_time is not None
    assert client.put(url + "/date", json={"preferred_date": None}).is_success
    assert client.get("/api/status").json()["movies"][1]["preferred_date"] is None
    assert client.put("/api/admin/movies/missing/date", json={"preferred_date": None}).status_code == 409


def test_independent_alert_controls_preserve_legacy_date_only(client):
    url = "/api/admin/movies/original/date"
    day = "2099-01-01"
    record = main.settings.movie_record()
    record.pop("any_date")
    record["preferred_date"] = day
    main.db.save_preferences({"watchlist": [record]}, False)
    assert main.settings.watched(main.db.preferences())[0].alert_dates == [day]
    main.db.record_scan(main.settings.watched(main.db.preferences())[0])
    assert client.put(url, json={"preferred_date": day, "any_date": True}).is_success
    movie = client.get("/api/status").json()["movies"][0]
    assert movie["last_checked"] is None
    assert [group["preferred_date"] for group in movie["alert_groups"]] == [None, day]
    assert client.put(url, json={"preferred_date": None, "any_date": False}).status_code == 409
    assert client.put(url, json={"preferred_date": day, "any_date": False}).is_success
    assert main.settings.watched(main.db.preferences())[0].alert_dates == [day]


def test_monitoring_settings(client, monkeypatch):
    monkeypatch.setattr(telegram, "branch_names", lambda s: s.known_branches)
    url = "/api/admin/settings"
    for value in (0, 1441, 1.5, True):
        assert client.put(url, json={"check_minutes": value}).status_code == 422
    for branches, primary in [([], ""), (["Unknown"], "Unknown"), (["SKS Tower"], "Other")]:
        assert client.put(url, json={"known_branches": branches, "primary_keyword": primary}).status_code == 400
    assert not main.db.preferences()
    assert client.put(url, json={"check_minutes": 5}).is_success
    assert main.scheduler.get_job("check").trigger.interval.total_seconds() == 300
    assert client.put(url, json={"known_branches": ["SKS Tower"], "primary_keyword": "SKS Tower"}).is_success
    status = client.get("/api/status").json()
    assert status["interval_minutes"] == 5
    assert status["branches_watched"] == ["SKS Tower"]
    assert status["primary_branch"] == "SKS Tower"


def test_telegram_controls_only_use_configured_admin(client, monkeypatch):
    send = Mock()
    monkeypatch.setattr(telegram, "send_message", send)
    assert client.put("/api/admin/settings", json={"telegram_alerts": False}).is_success
    assert not client.get("/api/status").json()["telegram_enabled"]
    assert client.post("/api/admin/test-telegram", json={"chat_id": 999}).is_success
    assert send.call_args.args[:2] == ("fake", 123456)
    monkeypatch.setattr(main, "settings", replace(main.settings, telegram_admin_id=None))
    assert client.post("/api/admin/test-telegram").status_code == 400
    assert client.put("/api/admin/settings", json={"telegram_alerts": True}).status_code == 400
    assert send.call_count == 1


def test_public_activity_hides_private_data(client):
    main.db.record_scan(main.settings, error="private scan error")
    main.db.record_notification("original", "SKS Tower", "telegram:123456", "url", True)
    main.db.record_notification("original", "SKS Tower", "hidden@example.org", "url", False,
                                error="private SMTP error")
    client.headers.clear()
    response = client.get("/api/status")
    assert response.json()["checks"][0]["title"] == "Original"
    assert response.json()["alerts_sent"] == 1
    assert all(secret not in response.text for secret in ("private", "123456", "hidden@example.org"))
