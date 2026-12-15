"""SMTP email sender. Credentials come ONLY from environment variables."""
import smtplib
import ssl
from email.message import EmailMessage
from html import escape

from .config import Settings


def build_message(s: Settings, to: str, branches) -> EmailMessage:
    first = branches[0]
    tag = " (PRIMARY)" if first.is_primary else ""
    msg = EmailMessage()
    msg["Subject"] = f"[{s.alert_label}] Tickets live · {s.movie_title} at {first.name}{tag}"
    msg["From"] = s.email_from
    msg["To"] = to
    lines = [s.alert_label, f"Tickets for {s.movie_title} are now LIVE:\n"]
    rows = []
    for b in branches:
        star = " [PRIMARY]" if b.is_primary else ""
        lines.append(f"- {b.name}{star}\n  {b.detail}\n  Book: {b.booking_url}\n")
        rows.append(
            f"<li><b>{escape(b.name)}{' (PRIMARY)' if b.is_primary else ''}</b><br>"
            f"{escape(b.detail)}<br>"
            f'<a href="{escape(b.booking_url)}">Open official booking page</a></li>')
    lines.append("Book fast - shows can sell out in minutes.")
    msg.set_content("\n".join(lines))
    msg.add_alternative(
        f"<div style='font-family:Arial,sans-serif'><h2>&#127903; {escape(s.movie_title)} "
        f"tickets are LIVE</h2><p>{escape(s.alert_label)}</p><ul>{''.join(rows)}</ul>"
        "<p>Book fast - shows can sell out in minutes.</p></div>", subtype="html")
    return msg


def send_alert(s: Settings, to: str, branches) -> None:
    if not s.smtp_configured:
        raise RuntimeError("SMTP is not configured (set SMTP_HOST/SMTP_USER/SMTP_PASSWORD)")
    msg = build_message(s, to, branches)
    _send(s, msg)


def send_test(s: Settings, to: str) -> None:
    if not s.smtp_configured:
        raise RuntimeError("SMTP is not configured")
    msg = EmailMessage()
    msg["Subject"] = "Star Cineplex Ticket Tracker - test email"
    msg["From"], msg["To"] = s.email_from, to
    msg.set_content("Email delivery works. You will be alerted when tickets go live.")
    _send(s, msg)


def _send(s: Settings, msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    if s.smtp_port == 465:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=30) as srv:
            srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as srv:
            srv.starttls(context=ctx)
            srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
