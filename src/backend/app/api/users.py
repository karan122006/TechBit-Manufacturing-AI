"""User management routes."""
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org, member_role
from app.models.user import User, UserMembership
from app.schemas.user import (
    UserCreate, UserRead, UserUpdate,
    UserMembershipCreate, UserMembershipRead,
)

router = APIRouter(prefix="/users", tags=["users"])

ALLOWED_ROLES = ("viewer", "clerk", "manager", "controller", "admin")


@router.get("/", response_model=List[UserRead])
def list_users(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List users in the current organization."""
    if not current_org_id:
        return []
    memberships = (
        db.query(UserMembership)
        .filter(UserMembership.org_id == current_org_id)
        .all()
    )
    user_ids = [m.user_id for m in memberships]
    from app.services.account_tokens import invited_user_ids

    users = db.query(User).filter(User.id.in_(user_ids)).all()
    invited = invited_user_ids(db, current_org_id)
    return [UserRead.model_validate(u).model_copy(update={"invited": u.id in invited}) for u in users]


@router.post("/", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    user_in: UserCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a new user and add to current organization (admin only)."""
    # Only an admin or controller of THIS company adds people; only an admin hands out admin/controller.
    my_role = member_role(db, current_user, current_org_id)
    if my_role not in ("admin", "controller"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admin or controller can create users",
        )
    if user_in.role not in ALLOWED_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid role. Allowed: {ALLOWED_ROLES}",
        )
    if user_in.role in ("admin", "controller") and my_role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin can give the admin or controller role",
        )
    existing = db.query(User).filter(User.email == user_in.email).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    from app.services.auth import get_password_hash
    user = User(
        email=user_in.email,
        full_name=user_in.full_name,
        hashed_password=get_password_hash(user_in.password),
        role=user_in.role,
        position=user_in.position,
        is_active=True,
    )
    db.add(user)
    db.flush()

    membership = UserMembership(
        user_id=user.id,
        org_id=current_org_id,
        role=user_in.role,
    )
    db.add(membership)
    db.commit()
    db.refresh(user)
    return user


@router.get("/{user_id}", response_model=UserRead)
def get_user(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get user details (must be in same org)."""
    membership = (
        db.query(UserMembership)
        .filter(
            UserMembership.user_id == user_id,
            UserMembership.org_id == current_org_id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User not in this organization",
        )
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return user


@router.put("/{user_id}", response_model=UserRead)
def update_user(
    user_id: UUID,
    user_in: UserUpdate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Update user details."""
    membership = (
        db.query(UserMembership)
        .filter(
            UserMembership.user_id == user_id,
            UserMembership.org_id == current_org_id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User not in this organization",
        )
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    update_data = user_in.model_dump(exclude_unset=True)
    is_self = user.id == current_user.id
    my_role = member_role(db, current_user, current_org_id)
    # Anyone may fix their own name; only a company admin changes names of others, roles or access.
    if not is_self and my_role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can change other users")
    if my_role != "admin" and {"role", "position", "is_active"} & update_data.keys():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can change roles, positions or access")
    if "role" in update_data and update_data["role"] not in ALLOWED_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid role. Allowed: {ALLOWED_ROLES}")
    removes_admin = membership.role == "admin" and (
        update_data.get("role", "admin") != "admin" or update_data.get("is_active") is False
    )
    if removes_admin:
        admins = (
            db.query(UserMembership)
            .filter(UserMembership.org_id == current_org_id, UserMembership.role == "admin")
            .count()
        )
        if admins <= 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A company needs at least one admin")
    for field, value in update_data.items():
        setattr(user, field, value)
    if "role" in update_data:
        membership.role = update_data["role"]
    db.commit()
    db.refresh(user)
    return user



def _require_inviter(db: Session, user: Any, org_id: UUID, role: str) -> None:
    my_role = member_role(db, user, org_id)
    if my_role not in ("admin", "controller"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admin or controller can invite people")
    if role not in ALLOWED_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid role. Allowed: {ALLOWED_ROLES}")
    if role in ("admin", "controller") and my_role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can give the admin or controller role")


@router.post("/invite", status_code=status.HTTP_201_CREATED)
def invite_user(
    body: dict,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Invite a colleague: an inactive account in this company plus a one-time link to set a password.

    The link is emailed when email is set up, and always returned so the admin can pass it on.
    """
    import secrets as _secrets

    from app.models.org import Organization
    from app.services.account_tokens import issue_token, link
    from app.services.auth import get_password_hash
    from app.services.mailer import mail_account, send_email

    email = str(body.get("email") or "").strip().lower()
    full_name = str(body.get("full_name") or "").strip() or email
    role = str(body.get("role") or "clerk")
    position = str(body.get("position") or "").strip()[:100] or None
    try:
        email = TypeAdapter(EmailStr).validate_python(email)
    except ValidationError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A valid email is required")
    _require_inviter(db, current_user, current_org_id, role)
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That email already has an account")
    user = User(email=email, full_name=full_name, role=role, position=position, is_active=False,
                hashed_password=get_password_hash(_secrets.token_urlsafe(32)))
    db.add(user)
    db.flush()
    db.add(UserMembership(user_id=user.id, org_id=current_org_id, role=role))
    token = issue_token(db, user, "invite", created_by=current_user.id, org_id=current_org_id)
    db.commit()
    org = db.query(Organization).filter(Organization.id == current_org_id).first()
    url = link("accept-invite", token)
    problem = send_email(
        email,
        f"You're invited to {org.name} on Eunomic",
        f"Hello {full_name},\n\n{current_user.full_name} invited you to check supplier invoices for {org.name}.\n"
        f"Choose your password here (the link works once):\n\n{url}\n",
        account=mail_account(db, current_org_id),
    )
    return {"user_id": str(user.id), "invite_url": url, "emailed": problem is None, "email_problem": problem}


@router.post("/{user_id}/reset-link")
def admin_reset_link(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """An admin makes a one-time reset link for a member (for when email is not set up)."""
    from app.services.account_tokens import issue_token, link

    if member_role(db, current_user, current_org_id) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    membership = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == user_id, UserMembership.org_id == current_org_id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not in this organization")
    user = db.query(User).filter(User.id == user_id).first()
    purpose = "reset" if user.is_active else "invite"
    token = issue_token(db, user, purpose, created_by=current_user.id, org_id=current_org_id)
    db.commit()
    return {"url": link("reset-password" if purpose == "reset" else "accept-invite", token), "purpose": purpose}
