"""Authentication routes: login, logout, register."""
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, oauth2_scheme
from app.config import settings
from app.models.revoked_token import RevokedToken
from app.models.user import User, UserMembership
from app.schemas.user import Token, TokenData, UserCreate, UserRead
from app.services import oauth
from app.services.account_tokens import (
    find_token, issue_token, link, live_invite, login_throttle, password_problem, recent_reset_requests,
)
from app.services.mailer import mail_account, send_email
from app.services.auth import (
    authenticate_user, create_access_token, password_version, decode_access_token, get_password_hash, verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

MAX_FAILED_LOGINS = 5
LOCK_DURATION_MINUTES = 15


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _signed_in(db: Session, user: User) -> dict:
    """Record the sign-in, clear failed attempts, and issue the session token."""
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = datetime.now(timezone.utc)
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

    return _signed_in(db, user)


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
    membership = db.query(UserMembership).filter(UserMembership.user_id == user.id).first()
    send_email(
        user.email,
        "Reset your Eunomic password",
        f"Hello {user.full_name},\n\nUse this link to choose a new password. It works once and expires in "
        f"{settings.password_reset_minutes} minutes:\n\n{link('reset-password', token)}\n\n"
        "If you did not ask for this, ignore this email; your password stays the same.",
        account=mail_account(db, membership.org_id if membership else None),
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


# ---------------------------------------------------------------------------
# Sign in with Google or Microsoft
# ---------------------------------------------------------------------------

OAUTH_COOKIE = "eunomic_signin"
OAUTH_PATH = "/api/v1/auth/oauth"


def _remember(response: Response, kind: str, data: dict) -> None:
    """Carry the sign-in between its steps in a signed cookie, so nothing secret is put in an address."""
    response.set_cookie(
        OAUTH_COOKIE, create_access_token({"typ": kind, **data}, timedelta(minutes=10)), max_age=600, path=OAUTH_PATH,
        httponly=True, samesite="lax", secure=settings.public_app_url.startswith("https"),
    )


def _remembered(request: Request, kind: str) -> dict:
    data = decode_access_token(request.cookies.get(OAUTH_COOKIE) or "") or {}
    return data if data.get("typ") == kind else {}


@router.get("/oauth/providers")
def oauth_providers():
    """Outside accounts people can sign in with. Ones not set up yet are listed only on a developer's machine."""
    return [
        {"id": p, "label": info["label"], "ready": oauth.ready(p), "url": oauth.url(p, "start")}
        for p, info in oauth.PROVIDERS.items() if oauth.ready(p) or not settings.is_production
    ]


@router.get("/oauth/{provider}/start")
def oauth_start(provider: str):
    if not oauth.ready(provider):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This sign-in is not set up")
    address, keep = oauth.begin(provider)
    response = RedirectResponse(address, status_code=302)
    _remember(response, "oauth_start", keep)
    return response


@router.get("/oauth/{provider}/callback")
def oauth_callback(provider: str, request: Request, code: str = "", state: str = "", error: str = ""):
    """The provider sends the person back here; the page then calls /oauth/finish for the outcome."""
    keep = _remembered(request, "oauth_start")
    try:
        if keep.get("provider") != provider or not secrets.compare_digest(keep["state"].encode(), state.encode()):
            raise oauth.SignInError("That sign-in expired or was started somewhere else. Try again.")
        if error or not code:
            raise oauth.SignInError("Sign-in was cancelled.")
        email, name = oauth.identity(provider, oauth.exchange(provider, code, keep["verifier"]), keep["nonce"])
        result = {"email": email, "full_name": name}
    except oauth.SignInError as exc:
        result = {"error": str(exc)}
    response = RedirectResponse(f"{settings.public_app_url.rstrip('/')}/?signin=done", status_code=302)
    _remember(response, "oauth_done", result)
    return response


@router.post("/oauth/finish")
def oauth_finish(body: dict, request: Request, response: Response, db: Session = Depends(get_db)):
    """Sign in the person the provider vouched for. Someone new names their company first and becomes its admin."""
    from app.api.orgs import create_organization
    from app.schemas.org import OrganizationCreate

    done = _remembered(request, "oauth_done")
    email = done.get("email")
    if not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=done.get("error") or "That sign-in expired. Try again.")
    user = db.query(User).filter(func.lower(User.email) == email).first()
    if user is not None and not user.is_active:
        invite = live_invite(db, user)
        if invite is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is turned off or its invitation has expired. Ask your admin.")
        user.is_active = True  # the invitation was for this address, and the provider proved they own it
        invite.used_at = datetime.now(timezone.utc)
    if user is None or db.query(UserMembership).filter(UserMembership.user_id == user.id).first() is None:
        company = str(body.get("company") or "").strip()[:255]
        if not company:
            return {"access_token": None, "email": email, "full_name": user.full_name if user else done["full_name"]}
        if user is None:
            user = User(email=email, full_name=str(body.get("full_name") or "").strip()[:255] or done["full_name"], role="viewer", is_active=True,
                        hashed_password=get_password_hash(secrets.token_urlsafe(32)))  # "Forgot password" can set a real one
            db.add(user)
            db.flush()
        slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")[:40] or "company"
        create_organization(OrganizationCreate(name=company, slug=f"{slug}-{secrets.token_hex(3)}"), db, user)
    response.delete_cookie(OAUTH_COOKIE, path=OAUTH_PATH)
    return _signed_in(db, user)
