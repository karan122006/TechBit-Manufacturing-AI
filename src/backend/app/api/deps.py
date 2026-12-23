"""API dependencies: database session and current user authentication."""
from typing import Annotated, Optional
from uuid import UUID

from fastapi import Depends, HTTPException, status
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
    return user


async def get_current_user_org(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
) -> UUID:
    """Get the user's organisation. Raises 403 if user has no organisation."""
    membership = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == current_user.id)
        .first()
    )
    if not membership or not membership.org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not belong to an organization",
        )
    return membership.org_id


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
