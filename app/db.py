"""SQLite storage. Every call opens a short-lived connection (thread-safe)."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipients (
    email TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branch_status (
    branch TEXT PRIMARY KEY,
    is_primary INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    booking_url TEXT,
    detail TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_key TEXT NOT NULL,
    branch TEXT NOT NULL,
    recipient TEXT NOT NULL,
    booking_url TEXT,
    ok INTEGER NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
-- Duplicate protection: only ONE successful alert per movie + branch + recipient.
CREATE UNIQUE INDEX IF NOT EXISTS uniq_sent
    ON notifications(movie_key, branch, recipient) WHERE ok = 1;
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

    # ---- meta ----
    def set_meta(self, key, value):
        with self.conn() as c:
            c.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_meta(self, key, default=None):
        with self.conn() as c:
            r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def preferences(self) -> dict:
        return json.loads(self.get_meta("preferences", "{}"))

    def save_preferences(self, preferences: dict, reset_scan: bool):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('preferences',?)",
                      (json.dumps(preferences),))
            if reset_scan:
                c.execute("DELETE FROM branch_status")
                c.execute("DELETE FROM meta WHERE key IN ('movie_found','poster_url','page_url')")
                c.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('awaiting_scan','1')")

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
    def save_scan(self, branches, movie_found: bool, poster_url, page_url):
        ts = now_iso()
        with self.conn() as c:
            for b in branches:
                c.execute(
                    "INSERT OR REPLACE INTO branch_status(branch,is_primary,status,booking_url,detail,updated_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (b.name, int(b.is_primary), b.status, b.booking_url, b.detail, ts),
                )
        self.set_meta("movie_found", "1" if movie_found else "0")
        if poster_url:
            self.set_meta("poster_url", poster_url)
        if page_url:
            self.set_meta("page_url", page_url)

    def list_branches(self):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM branch_status ORDER BY is_primary DESC, branch"
            ).fetchall()
        return [dict(r) for r in rows]

    def log_check(self, ok: bool, message: str = ""):
        with self.conn() as c:
            c.execute("DELETE FROM meta WHERE key='awaiting_scan'")
            c.execute(
                "INSERT INTO checks(checked_at,ok,message) VALUES(?,?,?)",
                (now_iso(), int(ok), message),
            )
            c.execute("DELETE FROM checks WHERE id NOT IN "
                      "(SELECT id FROM checks ORDER BY id DESC LIMIT 500)")

    def last_check(self):
        with self.conn() as c:
            r = c.execute("SELECT * FROM checks WHERE NOT EXISTS "
                          "(SELECT 1 FROM meta WHERE key='awaiting_scan') "
                          "ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None

    # ---- notifications ----
    def already_sent(self, movie_key, branch, recipient) -> bool:
        with self.conn() as c:
            r = c.execute(
                "SELECT 1 FROM notifications WHERE movie_key=? AND branch=? "
                "AND recipient=? AND ok=1",
                (movie_key, branch, recipient.lower()),
            ).fetchone()
        return r is not None

    def record_notification(self, movie_key, branch, recipient, url, ok, error=None):
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO notifications"
                "(movie_key,branch,recipient,booking_url,ok,error,sent_at) VALUES(?,?,?,?,?,?,?)",
                (movie_key, branch, recipient.lower(), url, int(ok), error, now_iso()),
            )

    def list_notifications(self, limit=50):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
