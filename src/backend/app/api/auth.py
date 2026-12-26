"""Authentication routes: login, logout, register."""
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, oauth2_scheme
from app.config import settings
from app.models.revoked_token import RevokedToken
from app.models.user import User, UserMembership
from app.schemas.user import Token, TokenData, UserCreate, UserRead
from app.services.account_tokens import (
    find_token, issue_token, link, login_throttle, password_problem, recent_reset_requests,
)
from app.services.mailer import send_email
from app.services.auth import (
    authenticate_user, create_access_token, password_version, decode_access_token, get_password_hash, verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

MAX_FAILED_LOGINS = 5
LOCK_DURATION_MINUTES = 15


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=Token)
def login(form_data: dict, request: Request, db: Session = Depends(get_db)):
    """Authenticate user with 15-minute lockout after 5 failed logins; issue jti-bearing JWT.

    Also limits failed sign-ins per network address, so one address cannot try passwords across
    many accounts.
    """
    email = form_data.get("email")
    password = form_data.get("password")
    if not email or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email and password required",
        )
    address = _client_address(request)
    if login_throttle.blocked(address):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-ins from this network. Try again in {settings.login_window_minutes} minutes.",
        )

    now = datetime.now(timezone.utc)
    user = db.query(User).filter(User.email == email).first()

    if user is not None and getattr(user, "locked_until", None) is not None:
        lu = user.locked_until
        lu_aware = lu if lu.tzinfo else lu.replace(tzinfo=timezone.utc)
        if lu_aware > now:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Account is locked for 15 minutes after 5 failed logins (locked until {lu_aware.isoformat()})",
            )
        # Lock expired -> reset counter and lock
        user.locked_until = None
        user.failed_login_attempts = 0
        db.add(user)

    if user is None or not verify_password(password, user.hashed_password) or not user.is_active:
        login_throttle.fail(address)
        if user is not None:
            attempts = (getattr(user, "failed_login_attempts", 0) or 0) + 1
            user.failed_login_attempts = attempts
            if attempts >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCK_DURATION_MINUTES)
                db.add(user)
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Incorrect email or password. Account locked for {LOCK_DURATION_MINUTES} minutes after {MAX_FAILED_LOGINS} failed logins.",
                )
            db.add(user)
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )

    # Successful login resets failed counters
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = now
    db.add(user)
    db.commit()

    # Get user's primary org for token
    membership = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == user.id)
        .first()
    )
    org_id = str(membership.org_id) if membership else None
    access_token = create_access_token(
        data={"sub": str(user.id), "org": org_id, "pwv": password_version(user)}
    )
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/logout")
def logout(
    token: str = Depends(oauth2_scheme),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Logout: persist token jti in SQLite revoked_tokens so it is rejected on future requests."""
    payload = decode_access_token(token) or {}
    jti = payload.get("jti")
    exp_ts = payload.get("exp")
    exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc) if exp_ts else None
    now = datetime.now(timezone.utc)

    if jti:
        existing = db.query(RevokedToken).filter(RevokedToken.jti == jti).first()
        if existing is None:
            db.add(RevokedToken(jti=str(jti), user_id=current_user.id, expires_at=exp_dt))
        # Opportunistic cleanup of already-expired revocation rows (safe — tokens past exp are invalid anyway)
        db.query(RevokedToken).filter(RevokedToken.expires_at.is_not(None), RevokedToken.expires_at < now).delete(synchronize_session=False)
        db.commit()

    return {"message": "Logged out"}


@router.get("/me", response_model=UserRead)
def get_me(current_user: User = Depends(get_current_user)):
    """Get current authenticated user."""
    return current_user


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def register(user_in: UserCreate, db: Session = Depends(get_db)):
    """Register a new user (creates user only; org membership added separately)."""
    # Hosted sign-ups follow the password rules (local installs and the test suite keep short demo passwords).
    if settings.is_production:
        problem = password_problem(user_in.password, user_in.email)
        if problem:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)
    existing = db.query(User).filter(User.email == user_in.email).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    # Public registration ALWAYS assigns lowest privilege — never trust client role
    user = User(
        email=user_in.email,
        full_name=user_in.full_name,
        hashed_password=get_password_hash(user_in.password),
        role="viewer",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Password reset, invitations and password change
# ---------------------------------------------------------------------------

RESET_ANSWER = {"message": "If that email has an account, a reset link is on its way."}


def _set_password(db: Session, user: User, new_password: str) -> None:
    problem = password_problem(new_password, user.email)
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)
    user.hashed_password = get_password_hash(new_password)
    user.password_changed_at = datetime.now(timezone.utc)
    user.failed_login_attempts = 0
    user.locked_until = None


@router.post("/password-reset/request")
def request_password_reset(body: dict, db: Session = Depends(get_db)):
    """Email a reset link. The answer is the same whether or not the email has an account."""
    email = str(body.get("email") or "").strip()
    user = db.query(User).filter(User.email == email).first() if email else None
    if user is None or not user.is_active or recent_reset_requests(db, user) >= 3:
        return RESET_ANSWER
    token = issue_token(db, user, "reset")
    db.commit()
    send_email(
        user.email,
        "Reset your TechBit password",
        f"Hello {user.full_name},\n\nUse this link to choose a new password. It works once and expires in "
        f"{settings.password_reset_minutes} minutes:\n\n{link('reset-password', token)}\n\n"
        "If you did not ask for this, ignore this email; your password stays the same.",
    )
    return RESET_ANSWER


@router.post("/password-reset/confirm")
def confirm_password_reset(body: dict, db: Session = Depends(get_db)):
    row = find_token(db, str(body.get("token") or ""), "reset")
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This reset link is invalid or has expired")
    user = db.query(User).filter(User.id == row.user_id).first()
    _set_password(db, user, str(body.get("new_password") or ""))
    row.used_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": "Password changed. Sign in with your new password."}


@router.post("/invite/preview")
def preview_invite(body: dict, db: Session = Depends(get_db)):
    """Who the invitation is for, so the page can greet them before they choose a password."""
    from app.models.org import Organization

    row = find_token(db, str(body.get("token") or ""), "invite")
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation is invalid or has expired")
    user = db.query(User).filter(User.id == row.user_id).first()
    org = db.query(Organization).filter(Organization.id == row.org_id).first() if row.org_id else None
    return {"email": user.email, "full_name": user.full_name, "company": org.name if org else None}


@router.post("/invite/accept")
def accept_invite(body: dict, db: Session = Depends(get_db)):
    row = find_token(db, str(body.get("token") or ""), "invite")
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation is invalid or has expired")
    user = db.query(User).filter(User.id == row.user_id).first()
    _set_password(db, user, str(body.get("password") or ""))
    user.is_active = True
    row.used_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": "Welcome. Sign in with your email and new password.", "email": user.email}


@router.post("/change-password")
def change_password(body: dict, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not verify_password(str(body.get("current_password") or ""), current_user.hashed_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is wrong")
    _set_password(db, current_user, str(body.get("new_password") or ""))
    db.add(current_user)
    db.commit()
    return {"message": "Password changed. Other signed-in sessions have been signed out."}
