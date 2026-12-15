import os
import tempfile
from dataclasses import replace

from app.config import load_settings
from app.db import Database
from app.monitor import run_check
from app.scraper import BranchResult, ScanResult, find_movie_links, parse_movie_page

S = replace(load_settings(), telegram_bot_token="")

LIVE_HTML = """
<html><head><meta property="og:image" content="/img/doomsday.jpg"></head><body>
<h1>Avengers: Doomsday</h1>
<div class="branch"><h3>Bashundhara City</h3>
  <a href="/book/101">07:30 PM</a> <a href="/book/102" class="disabled">09:30 PM</a></div>
<div class="branch"><h3>SKS Tower</h3><a href="/book/201">Sold Out</a></div>
</body></html>"""

NOT_LIVE_HTML = """<html><body><h1>Avengers: Doomsday</h1>
<div><h3>Bashundhara City</h3><span>Coming Soon</span></div></body></html>"""

OTHER_MOVIE = "<html><body><h1>Some Other Film</h1><a href='/book/1'>07:30 PM</a></body></html>"


def test_live_detected_only_for_bookable_branch():
    found, poster, res = parse_movie_page(LIVE_HTML, "https://x.test/m/1", S)
    assert found and poster == "https://x.test/img/doomsday.jpg"
    assert res["Bashundhara City"].status == "LIVE"
    assert res["Bashundhara City"].booking_url == "https://x.test/book/101"
    assert res["SKS Tower"].status == "NOT_LIVE"  # sold out must not count


def test_not_live_and_wrong_movie_are_safe():
    _, _, res = parse_movie_page(NOT_LIVE_HTML, "https://x.test/m/1", S)
    assert all(b.status != "LIVE" for b in res.values())
    found, _, res = parse_movie_page(OTHER_MOVIE, "https://x.test/m/2", S)
    assert not found and res == {}


def test_find_movie_links():
    html = '<a href="/movies/avengers-doomsday">Avengers: Doomsday</a><a href="/m/x">Other</a>'
    assert find_movie_links(html, "https://x.test", S.movie_tokens) == ["https://x.test/movies/avengers-doomsday"]


def _scan_live(_s):
    return ScanResult(True, None, "https://x.test", [
        BranchResult("SKS Tower", "LIVE", False, "https://x.test/b/2"),
        BranchResult("Bashundhara City", "LIVE", True, "https://x.test/b/1"),
    ])


def test_no_duplicates_and_primary_first():
    with tempfile.TemporaryDirectory() as d:
        db = Database(os.path.join(d, "t.db")); db.init()
        db.add_recipient("a@example.com"); db.add_recipient("b@example.com")
        sent = []
        send = lambda s, to, branches: sent.append((to, [b.name for b in branches]))
        run_check(db, S, _scan_live, send)
        run_check(db, S, _scan_live, send)  # second cycle must NOT resend
        assert len(sent) == 2
        assert sent[0][1][0] == "Bashundhara City"
        assert len(db.list_notifications()) == 4


def test_failed_email_is_retried_not_marked_sent():
    with tempfile.TemporaryDirectory() as d:
        db = Database(os.path.join(d, "t.db")); db.init(); db.add_recipient("a@example.com")
        def boom(*a): raise RuntimeError("smtp down")
        run_check(db, S, _scan_live, boom)
        assert not db.already_sent(S.movie_key, "Bashundhara City", "a@example.com")
        ok = []
        run_check(db, S, _scan_live, lambda s, to, b: ok.append(to))
        assert ok == ["a@example.com"]


def test_site_error_sends_nothing():
    with tempfile.TemporaryDirectory() as d:
        db = Database(os.path.join(d, "t.db")); db.init(); db.add_recipient("a@example.com")
        def down(_s): raise ConnectionError("site down")
        sent = []
        r = run_check(db, S, down, lambda *a: sent.append(1))
        assert r["ok"] is False and not sent
