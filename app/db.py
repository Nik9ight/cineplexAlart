"""SQLite storage. Every call opens a short-lived connection (thread-safe)."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import any_date_enabled

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipients (
    email TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movie_scans (
    movie_key TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_key TEXT NOT NULL,
    branch TEXT NOT NULL,
    recipient TEXT NOT NULL,
    preferred_date TEXT NOT NULL DEFAULT '',
    booking_url TEXT,
    ok INTEGER NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    message TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str):
        self.path = path

    @contextmanager
    def conn(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def init(self):
        with self.conn() as c:
            c.executescript(SCHEMA)
            # Legacy deliveries belong to the unrestricted (any date) preference.
            c.execute("BEGIN IMMEDIATE")
            if "preferred_date" not in {r["name"] for r in c.execute("PRAGMA table_info(notifications)")}:
                c.execute("ALTER TABLE notifications ADD COLUMN preferred_date TEXT NOT NULL DEFAULT ''")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uniq_sent_by_date "
                      "ON notifications(movie_key, branch, recipient, preferred_date) WHERE ok = 1")
            c.execute("DROP INDEX IF EXISTS uniq_sent")

    # ---- meta ----
    def preferences(self) -> dict:
        with self.conn() as c:
            row = c.execute("SELECT value FROM meta WHERE key='preferences'").fetchone()
        return json.loads(row["value"]) if row else {}

    def save_preferences(self, preferences: dict, reset_scan: bool):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('preferences',?)",
                      (json.dumps(preferences),))
            if reset_scan:
                c.execute("DELETE FROM movie_scans")
            elif "watchlist" in preferences:
                def alerts(record):
                    return any_date_enabled(record), record.get("preferred_date")

                dates = {m["movie_key"]: alerts(m) for m in preferences["watchlist"]}
                for row in c.execute("SELECT movie_key,snapshot FROM movie_scans").fetchall():
                    key = row["movie_key"]
                    if key not in dates or dates[key] != alerts(json.loads(row["snapshot"])):
                        c.execute("DELETE FROM movie_scans WHERE movie_key=?", (row["movie_key"],))

    # ---- recipients ----
    def add_recipient(self, email: str) -> bool:
        with self.conn() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO recipients(email,created_at) VALUES(?,?)",
                (email.lower(), now_iso()),
            )
            return cur.rowcount == 1

    def remove_recipient(self, email: str):
        with self.conn() as c:
            c.execute("DELETE FROM recipients WHERE email=?", (email.lower(),))

    def list_recipients(self) -> list[str]:
        with self.conn() as c:
            return [r["email"] for r in c.execute(
                "SELECT email FROM recipients WHERE active=1 ORDER BY created_at")]

    # ---- scan results ----
    def record_scan(self, movie, result=None, error=None):
        ts = now_iso()
        groups = []
        if result:
            for day, results in result.alert_groups(movie):
                branches = [{"branch": b.name, "is_primary": b.is_primary, "status": b.status,
                             "booking_url": b.booking_url, "detail": b.detail, "updated_at": ts}
                            for b in sorted(results, key=lambda b: (not b.is_primary, b.name))]
                groups.append({"preferred_date": day, "branches": branches})
        found = bool(result and result.movie_found)
        message = error or ("OK" if found else "Movie not found on the site")
        snapshot = {
            "preferred_date": movie.preferred_date, "any_date": movie.any_date,
            "poster_url": result.poster_url if result else None,
            "backdrop_url": result.backdrop_url if result else None,
            "page_url": result.page_url if result else None,
            "found_on_site": found, "alert_groups": groups,
            "branches": groups[0]["branches"] if groups else [],
            "any_live": any(b["status"] == "LIVE" and b["booking_url"]
                            for group in groups for b in group["branches"]),
            "last_checked": ts, "last_check_ok": error is None, "last_check_message": message,
        }
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO movie_scans(movie_key,snapshot) VALUES(?,?)",
                      (movie.movie_key, json.dumps(snapshot)))
            c.execute("INSERT INTO checks(checked_at,ok,message) VALUES(?,?,?)",
                      (ts, int(error is None), f"{movie.movie_title} — {message}"))
            c.execute("DELETE FROM checks WHERE id NOT IN "
                      "(SELECT id FROM checks ORDER BY id DESC LIMIT 500)")

    def movie_statuses(self, movies):
        with self.conn() as c:
            scans = {r["movie_key"]: json.loads(r["snapshot"])
                     for r in c.execute("SELECT movie_key,snapshot FROM movie_scans")}
        statuses = []
        for m in movies:
            snapshot = scans.get(m.movie_key, {})
            if (any_date_enabled(snapshot), snapshot.get("preferred_date")) != (m.any_date, m.preferred_date):
                snapshot = {}
            groups = snapshot.get("alert_groups") or [
                {"preferred_date": day, "branches": snapshot.get("branches", [])} for day in m.alert_dates
            ]
            statuses.append({
                "movie_key": m.movie_key, "title": m.movie_title, "preferred_date": m.preferred_date,
                "poster_url": None, "page_url": m.movie_url, "found_on_site": False,
                "any_date": m.any_date, "branches": [], "any_live": False, "last_checked": None,
                "last_check_ok": None, "last_check_message": None, **snapshot, "alert_groups": groups,
            })
        return statuses

    # ---- notifications ----
    def sent_count(self):
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM notifications WHERE ok=1").fetchone()[0]

    def recent_checks(self, limit=30):
        with self.conn() as c:
            rows = c.execute("SELECT checked_at, ok, message FROM checks ORDER BY id DESC LIMIT ?",
                             (limit,)).fetchall()
        # Report the title and outcome, never internal exception details.
        return [{"checked_at": r["checked_at"], "ok": bool(r["ok"]),
                 "title": r["message"].partition(" — ")[0] if " — " in (r["message"] or "") else None}
                for r in rows]

    def already_sent(self, movie_key, branch, recipient, preferred_date=None) -> bool:
        with self.conn() as c:
            r = c.execute(
                "SELECT 1 FROM notifications WHERE movie_key=? AND branch=? "
                "AND recipient=? AND preferred_date=? AND ok=1",
                (movie_key, branch, recipient.lower(), preferred_date or ""),
            ).fetchone()
        return r is not None

    def record_notification(self, movie_key, branch, recipient, url, ok, error=None, preferred_date=None):
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO notifications"
                "(movie_key,branch,recipient,booking_url,ok,error,sent_at,preferred_date) VALUES(?,?,?,?,?,?,?,?)",
                (movie_key, branch, recipient.lower(), url, int(ok), error, now_iso(), preferred_date or ""),
            )

    def list_notifications(self, limit=50):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
