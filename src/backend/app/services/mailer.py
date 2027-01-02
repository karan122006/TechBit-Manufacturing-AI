"""Outgoing email, through the company's own account (Integrations page) or the server's SMTP settings.

When neither is set, nothing is sent and the caller shows the message or link instead.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import logging
import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from typing import Optional
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from app.config import settings

log = logging.getLogger("techbit.mail")

NOT_CONNECTED = "No email account is connected"


@dataclass
class MailAccount:
    host: str
    port: int
    user: str
    password: str
    sender: str
    starttls: bool = True


def _fernet() -> Fernet:
    key = hashlib.sha256(b"org-smtp-password:" + settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_password(password: str) -> str:
    return _fernet().encrypt(password.encode()).decode()


def mail_account(db: Session, org_id: Optional[UUID]) -> Optional[MailAccount]:
    """The company's connected account, else the server-wide one, else None."""
    from app.models.org import Organization

    org = db.query(Organization).filter(Organization.id == org_id).first() if org_id else None
    if org and org.smtp_host:
        try:
            password = _fernet().decrypt(org.smtp_password_enc.encode()).decode()
        except (InvalidToken, AttributeError):  # SECRET_KEY changed since it was saved
            log.warning("saved email password for company %s cannot be read; connect it again", org.id)
        else:
            return MailAccount(org.smtp_host, org.smtp_port, org.smtp_user, password, formataddr((org.name, org.smtp_from)))
    if settings.smtp_host.strip():
        return MailAccount(settings.smtp_host, settings.smtp_port, settings.smtp_user, settings.smtp_password,
                           settings.smtp_from, settings.smtp_starttls)
    return None


def _check_public_host(host: str) -> None:
    """On a hosted server a company must not be able to point us at machines inside our own network."""
    for info in socket.getaddrinfo(host, None):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise OSError("private address")


def send_email(to: str, subject: str, body: str, reply_to: Optional[str] = None,
               account: Optional[MailAccount] = None) -> Optional[str]:
    """Send a plain-text email. Returns None when it was sent, otherwise why it was not."""
    if account is None:
        return NOT_CONNECTED
    msg = EmailMessage()
    msg["From"] = account.sender
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    try:
        if settings.is_production and account.host != settings.smtp_host:
            _check_public_host(account.host)
        tls = ssl.create_default_context()  # checks the server's certificate before a password is sent
        if account.port == 465:
            connection = smtplib.SMTP_SSL(account.host, account.port, timeout=15, context=tls)
        else:
            connection = smtplib.SMTP(account.host, account.port, timeout=15)
        with connection as smtp:
            if account.starttls and account.port != 465:
                smtp.starttls(context=tls)
            if account.user:
                smtp.ehlo_or_helo_if_needed()
                if "PLAIN" in smtp.esmtp_features.get("auth", "").split():
                    # One attempt only: Gmail hangs up after a refusal, and a second try would hide its answer
                    smtp.esmtp_features["auth"] = "PLAIN"
                smtp.login(account.user, account.password)
            smtp.send_message(msg)
        return None
    except smtplib.SMTPAuthenticationError:
        problem = ("Google refused this address and app password. Create the app password while signed in to the same Google account as the address you typed"
                   if account.host == "smtp.gmail.com" else
                   "The email provider refused the username or password. Most providers need an app password, not your normal one")
    except smtplib.SMTPNotSupportedError:
        problem = "This mail server does not support a secure sign-in on that port. Try port 587 or 465"
    except smtplib.SMTPRecipientsRefused:
        problem = f"The email provider refused the address {to}"
    except smtplib.SMTPSenderRefused:
        problem = "The email provider does not allow sending from that address"
    except ssl.SSLCertVerificationError:
        problem = f"The security certificate of {account.host} could not be verified, so the password was not sent"
    except UnicodeError:
        problem = "The username or password contains characters that email servers do not accept"
    except smtplib.SMTPServerDisconnected:
        problem = f"{account.host} answered but closed the connection before the message was sent. Check the port, then try again"
    except smtplib.SMTPException as exc:
        log.warning("email to %s failed: %s", to, exc.__class__.__name__)
        problem = f"{account.host} did not accept the message"
    except socket.gaierror:
        problem = f"There is no server called {account.host}, or this computer is offline"
    except OSError as exc:
        log.warning("email to %s failed: %s", to, exc.__class__.__name__)
        problem = f"Could not reach {account.host} on port {account.port}. Check the server name and port"
    log.warning("email not sent: %s", problem)
    return problem
