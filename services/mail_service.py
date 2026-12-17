"""Outgoing e-mail for one-time codes (standard-library SMTP, no extra packages).

Configure with environment variables (see .env.example):
    SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_TLS (1)

Without SMTP settings the app runs in *console mode* on a development laptop: the e-mail is printed in the
server terminal instead of being sent. In production, missing SMTP settings means nothing is sent.
"""

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

logger = logging.getLogger("smart_opd.mail")


def smtp_configured() -> bool:
    return bool(os.environ.get("SMTP_HOST", "").strip())


def delivery_mode() -> str:
    """'smtp' (real e-mail), 'console' (development: printed in the terminal) or 'off'."""
    if smtp_configured():
        return "smtp"
    return "off" if os.environ.get("SMART_OPD_ENV", "development").strip().lower() == "production" else "console"


def send_email(to_address: str, subject: str, body: str) -> bool:
    """Send one message. Returns True when it was handed to the mail server (or printed in console mode)."""
    mode = delivery_mode()
    if mode == "console":
        print(f"\n[DEV MAIL - not really sent] To: {to_address}\nSubject: {subject}\n{body}\n", flush=True)
        return True
    if mode == "off":
        logger.error("E-mail requested but SMTP is not configured.")
        return False

    host = os.environ["SMTP_HOST"].strip()
    port = int(os.environ.get("SMTP_PORT", "587") or 587)
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", "").strip() or user or "no-reply@smart-opd.local"
    use_tls = os.environ.get("SMTP_TLS", "1").strip().lower() not in ("0", "false", "no", "off")

    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to_address, subject
    msg.set_content(body)
    try:
        context = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if port != 465 and use_tls:
                server.starttls(context=context)
            if user:
                server.login(user, password)
            server.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("E-mail send failed: %s", exc.__class__.__name__)
        return False
