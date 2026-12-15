"""One monitoring cycle: scan -> save -> alert (primary branch first, no duplicates)."""
import logging

from . import notifier, telegram
from .config import Settings
from .db import Database
from .scraper import scan as default_scan

log = logging.getLogger("monitor")


def run_check(db: Database, s: Settings, scan_fn=default_scan, send_fn=notifier.send_alert) -> dict:
    try:
        result = scan_fn(s)
    except Exception as e:  # noqa: BLE001  (site down, timeout, layout change...)
        log.exception("Check failed")
        db.log_check(False, f"{type(e).__name__}: {e}"[:300])
        return {"ok": False, "sent": 0}

    db.save_scan(result.branches, result.movie_found, result.poster_url, result.page_url)
    msg = "OK" if result.movie_found else "OK - movie not found on the site yet"
    db.log_check(True, msg)

    live = [b for b in result.branches if b.status == "LIVE" and b.booking_url]
    live.sort(key=lambda b: (not b.is_primary, b.name))  # Bashundhara City first
    sent = 0
    recipients = db.list_recipients()
    if s.telegram_enabled:
        recipients.insert(0, f"telegram:{s.telegram_admin_id}")
    for recipient in recipients:
        pending = [b for b in live if not db.already_sent(s.movie_key, b.name, recipient)]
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
            db.record_notification(s.movie_key, b.name, recipient, b.booking_url, error is None, error)
    return {"ok": True, "live": [b.name for b in live], "sent": sent}
