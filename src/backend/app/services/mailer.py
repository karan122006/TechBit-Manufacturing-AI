"""Outgoing email. Without SMTP settings nothing is sent and the caller shows the link instead."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

log = logging.getLogger("techbit.mail")


def email_configured() -> bool:
    return bool(settings.smtp_host.strip())


def send_email(to: str, subject: str, body: str) -> bool:
    """Send a plain-text email. Returns False when email is not configured or sending failed."""
    if not email_configured():
        return False
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException) as exc:
        log.warning("email to %s failed: %s", to, exc.__class__.__name__)
        return False
