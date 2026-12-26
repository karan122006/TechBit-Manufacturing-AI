"""Organization routes."""
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.config import settings
from app.models.org import Organization
from app.models.user import User, UserMembership
from app.schemas.org import (
    OrganizationCreate, OrganizationRead, OrganizationUpdate,
)
from app.services.audit import create_audit_entry, get_last_audit_hash

router = APIRouter(prefix="/orgs", tags=["organizations"])


@router.post("/", response_model=OrganizationRead, status_code=status.HTTP_201_CREATED)
def create_organization(
    org_in: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    """Create a new organization (company setup). An account belongs to one company."""
    if db.query(UserMembership).filter(UserMembership.user_id == current_user.id).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account already belongs to a company. Ask its admin to invite you instead.",
        )
    existing = (
        db.query(Organization).filter(Organization.slug == org_in.slug).first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Organization slug already exists",
        )
    org = Organization(
        slug=org_in.slug,
        name=org_in.name,
        currency=org_in.currency,
        timezone=org_in.timezone,
        is_active=org_in.is_active,
        tax_id=org_in.tax_id,
    )
    from app.services.subscription import start_trial

    start_trial(org)
    db.add(org)
    db.flush()

    # Add creator as admin member (sync User.role so permission checks align)
    membership = UserMembership(
        user_id=current_user.id,
        org_id=org.id,
        role="admin",
    )
    db.add(membership)
    current_user.role = "admin"

    # Audit log
    prev_hash = get_last_audit_hash(db, org.id)
    create_audit_entry(
        db=db,
        org_id=org.id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="org.created",
        entity_type="organization",
        entity_id=str(org.id),
        after={"name": org.name, "slug": org.slug},
        prev_hash=prev_hash,
        hash_value="",  # will be set by create_audit_entry
    )

    db.commit()
    db.refresh(org)
    return org


@router.get("/", response_model=List[OrganizationRead])
def list_organizations(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    """List organizations the current user belongs to."""
    memberships = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == current_user.id)
        .all()
    )
    org_ids = [m.org_id for m in memberships]
    if not org_ids:
        return []
    orgs = db.query(Organization).filter(Organization.id.in_(org_ids)).all()
    return orgs


@router.get("/subscription", response_model=dict)
def get_subscription(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """This company's plan, paid-until date and whether it is read-only."""
    from app.services.subscription import status as sub_status

    org = db.query(Organization).filter(Organization.id == current_org_id).first()
    return sub_status(org)


@router.get("/{org_id}", response_model=OrganizationRead)
def get_organization(
    org_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get organization details (user must be a member)."""
    # Check membership
    membership = (
        db.query(UserMembership)
        .filter(
            UserMembership.user_id == current_user.id,
            UserMembership.org_id == org_id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this organization",
        )
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )
    return org


@router.put("/{org_id}", response_model=OrganizationRead)
def update_organization(
    org_id: UUID,
    org_in: OrganizationUpdate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Update organization settings."""
    membership = (
        db.query(UserMembership)
        .filter(
            UserMembership.user_id == current_user.id,
            UserMembership.org_id == org_id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this organization",
        )
    if membership.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can change company settings")
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )
    update_data = org_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(org, field, value)
    db.commit()
    db.refresh(org)
    return org
