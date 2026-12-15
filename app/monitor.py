"""One monitoring cycle: scan -> save -> alert (primary branch first, no duplicates)."""
import logging
from dataclasses import replace

from . import notifier, telegram
from .config import Settings
from .db import Database
from .scraper import scan as default_scan

log = logging.getLogger("monitor")


def run_check(db: Database, s: Settings, scan_fn=default_scan, send_fn=None) -> dict:
    try:
        result = scan_fn(s)
    except Exception as e:  # noqa: BLE001  (site down, timeout, layout change...)
        log.exception("Check failed")
        db.record_scan(s, error=f"{type(e).__name__}: {e}"[:300])
        return {"ok": False, "sent": 0}

    db.record_scan(s, result)

    recipients = db.list_recipients() if s.smtp_configured or send_fn is not None else []
    if send_fn is None:
        send_fn = notifier.send_alert
    if s.telegram_enabled:
        recipients.insert(0, f"telegram:{s.telegram_admin_id}")
    sent = 0
    names = []
    for day, branches in result.alert_groups(s):
        live = [b for b in branches if b.status == "LIVE" and b.booking_url]
        live.sort(key=lambda b: (not b.is_primary, b.name))
        names.extend(b.name for b in live)
        alert = replace(s, preferred_date=day, any_date=day is None)
        sent += _deliver(db, alert, live, recipients, send_fn)
    return {"ok": True, "live": list(dict.fromkeys(names)), "sent": sent}


def _deliver(db, s, live, recipients, send_fn):
    sent = 0
    for recipient in recipients:
        pending = [b for b in live if not db.already_sent(s.movie_key, b.name, recipient, s.preferred_date)]
        if not pending:
            continue
        is_telegram = recipient.startswith("telegram:") and "@" not in recipient
        error = None
        try:
            if is_telegram:
                telegram.send_alert(s, pending)
            else:
                send_fn(s, recipient, pending)
            sent += 1
        except Exception as e:  # noqa: BLE001
            error = "Telegram delivery failed" if is_telegram else str(e)[:200]
            log.error("Alert delivery failed: %s", error)
        for b in pending:
            db.record_notification(s.movie_key, b.name, recipient, b.booking_url, error is None, error,
                                   preferred_date=s.preferred_date)
    return sent
