"""Password reset and invitation links, password rules, and sign-in throttling by address."""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.models.account_token import AccountToken
from app.models.user import User

MIN_PASSWORD_LENGTH = 10


def password_problem(password: str, email: str = "") -> Optional[str]:
    """Why a new password is not acceptable, or None. Applies to resets, invitations and changes."""
    if len(password or "") < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters"
    if password.isdigit():
        return "Use letters as well as numbers"
    local = (email or "").split("@")[0].lower()
    if local and len(local) >= 4 and local in password.lower():
        return "Do not use your email name in the password"
    if password.lower() in {"password123", "techbit123", "qwerty12345", "1234567890a", "admin12345"}:
        return "This password is too common"
    return None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user: User, purpose: str, created_by: Optional[UUID] = None,
                org_id: Optional[UUID] = None) -> str:
    """Create a one-time link token (only its hash is stored). Earlier unused ones of the same purpose end."""
    now = datetime.now(timezone.utc)
    db.query(AccountToken).filter(
        AccountToken.user_id == user.id, AccountToken.purpose == purpose, AccountToken.used_at.is_(None)
    ).update({AccountToken.used_at: now}, synchronize_session=False)
    life = timedelta(minutes=settings.password_reset_minutes) if purpose == "reset" else timedelta(days=settings.invite_days)
    token = secrets.token_urlsafe(32)
    db.add(AccountToken(user_id=user.id, org_id=org_id, purpose=purpose, token_hash=_hash(token),
                        expires_at=now + life, created_by=created_by))
    return token


def find_token(db: Session, token: str, purpose: str) -> Optional[AccountToken]:
    """The live token row, or None if unknown, used or expired."""
    if not token:
        return None
    row = db.query(AccountToken).filter(AccountToken.token_hash == _hash(token), AccountToken.purpose == purpose).first()
    return row if _live(row) else None


def live_invite(db: Session, user: User) -> Optional[AccountToken]:
    """This person's open invitation, or None."""
    rows = db.query(AccountToken).filter(AccountToken.user_id == user.id, AccountToken.purpose == "invite")
    return next((r for r in rows if _live(r)), None)


def _live(row: Optional[AccountToken]) -> bool:
    if row is None or row.used_at is not None:
        return False
    exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
    return exp > datetime.now(timezone.utc)


def link(path: str, token: str) -> str:
    return f"{settings.public_app_url.rstrip('/')}/{path}?token={token}"


def invited_user_ids(db: Session, org_id: UUID) -> set[UUID]:
    """People added to this company who have not chosen a password yet (their link may have expired)."""
    rows = db.query(AccountToken.user_id).join(User, User.id == AccountToken.user_id).filter(
        AccountToken.org_id == org_id, AccountToken.purpose == "invite", AccountToken.used_at.is_(None), User.is_active.is_(False)
    )
    return {r.user_id for r in rows}


def recent_reset_requests(db: Session, user: User, within_minutes: int = 60) -> int:
    since = datetime.now(timezone.utc) - timedelta(minutes=within_minutes)
    return db.query(AccountToken).filter(
        AccountToken.user_id == user.id, AccountToken.purpose == "reset", AccountToken.created_at >= since
    ).count()


class AddressThrottle:
    """Failed sign-ins per network address in a sliding window (one API process; enough for one server)."""

    def __init__(self) -> None:
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _window(self) -> float:
        return settings.login_window_minutes * 60.0

    def blocked(self, address: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._fails.get(address)
            if not q:
                return False
            while q and now - q[0] > self._window():
                q.popleft()
            return len(q) >= settings.login_max_failures_per_ip

    def fail(self, address: str) -> None:
        with self._lock:
            self._fails.setdefault(address, deque()).append(time.monotonic())

    def clear(self) -> None:
        with self._lock:
            self._fails.clear()


login_throttle = AddressThrottle()


class RequestRateLimiter:
    """Per-address request cap in a 60s sliding window. A coarse safety net against automated abuse;
    real volumetric DDoS is still the reverse proxy / CDN's job. Real client addresses only — the
    test client and unknown hosts are skipped so normal bursts and the test suite are unaffected."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def blocked(self, request) -> bool:
        host = request.client.host if request.client else "unknown"
        if host in ("unknown", "testclient"):
            return False
        limit = settings.auth_rate_limit_per_minute
        if limit <= 0:
            return False
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(host, deque())
            while q and now - q[0] > 60.0:
                q.popleft()
            q.append(now)
            return len(q) > limit

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


auth_rate_limiter = RequestRateLimiter()
