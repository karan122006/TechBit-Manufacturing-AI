"""API dependencies: database session and current user authentication."""
from typing import Annotated, Optional
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.revoked_token import RevokedToken
from app.models.user import User, UserMembership

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(
            token, settings.secret_key, algorithms=[settings.algorithm]
        )
        user_id: Optional[str] = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    # Stage 2 Task 6: reject tokens revoked on logout (jti stored in SQLite revoked_tokens)
    jti = payload.get("jti")
    if jti:
        revoked = db.query(RevokedToken).filter(RevokedToken.jti == jti).first()
        if revoked is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked (logged out)",
                headers={"WWW-Authenticate": "Bearer"},
            )

    try:
        user_uuid = UUID(user_id) if isinstance(user_id, str) else user_id
    except (ValueError, AttributeError):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_uuid).first()
    if user is None or not user.is_active:
        raise credentials_exception
    from app.services.auth import password_version

    if int(payload.get("pwv") or 0) != password_version(user):
        raise credentials_exception  # signed in before the password changed
    return user


async def get_current_user_org(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Session = Depends(get_db),
) -> UUID:
    """The company this request acts for. Raises 403 if the user belongs to none.

    The company named in the sign-in token wins when the user is still a member of it; otherwise
    the user's oldest membership. Every query that touches company data filters on this id.
    """
    memberships = db.query(UserMembership).filter(UserMembership.user_id == current_user.id)
    membership = None
    try:
        claimed = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm]).get("org")
        if claimed:
            membership = memberships.filter(UserMembership.org_id == UUID(str(claimed))).first()
    except (JWTError, ValueError):
        membership = None
    if membership is None:
        membership = memberships.order_by(UserMembership.created_at).first()
    if not membership or not membership.org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not belong to an organization",
        )
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _refuse_writes_if_lapsed(db, membership.org_id, request.url.path)
    return membership.org_id


def _refuse_writes_if_lapsed(db: Session, org_id: UUID, path: str) -> None:
    """A company whose subscription lapsed can read and export everything but not change records."""
    from app.models.org import Organization
    from app.services.subscription import WRITE_ALLOWED_WHEN_LAPSED, status as sub_status

    if path.startswith(WRITE_ALLOWED_WHEN_LAPSED):
        return
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if org is not None and sub_status(org)["read_only"]:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Your TechBit subscription has lapsed. Everything stays readable and exportable; "
                   "renew to add or change records.",
        )


async def require_admin_or_controller(
    current_user: Annotated[User, Depends(get_current_user)],
    current_org_id: UUID = Depends(get_current_user_org),
    db: Session = Depends(get_db),
) -> User:
    """Require admin or controller role in the current organization."""
    membership = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == current_user.id, UserMembership.org_id == current_org_id)
        .first()
    )
    role = membership.role if membership else current_user.role
    if role not in ("admin", "controller"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin or controller role required",
        )
    return current_user


def member_role(db: Session, user: User, org_id: UUID) -> str:
    """The user's role in this company (from the membership, never the account-wide field)."""
    m = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == user.id, UserMembership.org_id == org_id)
        .first()
    )
    return m.role if m else "viewer"


async def require_admin(
    current_user: Annotated[User, Depends(get_current_user)],
    current_org_id: UUID = Depends(get_current_user_org),
    db: Session = Depends(get_db),
) -> User:
    """Require the admin role in the current company."""
    if member_role(db, current_user, current_org_id) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return current_user
