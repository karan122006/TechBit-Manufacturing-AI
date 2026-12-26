"""Organization routes."""
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org, member_role
from app.config import settings
from app.models.org import Organization
from app.models.user import User, UserMembership
from app.schemas.org import (
    EmailAccountIn, OrganizationCreate, OrganizationRead, OrganizationUpdate,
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


def _admin_org(db: Session, user: Any, org_id: UUID) -> Organization:
    if member_role(db, user, org_id) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can change the email account")
    return db.query(Organization).filter(Organization.id == org_id).first()


def _email_status(db: Session, org: Organization, admin: bool) -> dict:
    from app.services.mailer import mail_account

    out = {"connected": mail_account(db, org.id) is not None, "own_account": bool(org.smtp_host)}
    if admin and org.smtp_host:  # never the password
        out |= {"host": org.smtp_host, "port": org.smtp_port, "username": org.smtp_user, "from_email": org.smtp_from}
    return out


@router.get("/email-account", response_model=dict)
def get_email_account(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Whether this company can send email, and (for an admin) through which account."""
    org = db.query(Organization).filter(Organization.id == current_org_id).first()
    return _email_status(db, org, member_role(db, current_user, current_org_id) == "admin")


@router.put("/email-account", response_model=dict)
def connect_email_account(
    body: EmailAccountIn,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Connect the company's email account. Saved only after a test message to its own address goes out."""
    from email.utils import formataddr

    from app.services.mailer import MailAccount, encrypt_password, mail_account, send_email

    org = _admin_org(db, current_user, current_org_id)
    password = (body.password or "").strip()
    if body.host == "smtp.gmail.com":
        password = "".join(password.split())  # Google shows app passwords in groups of four
    if not password:
        # The saved password may only be reused for the same account, never sent to a different server
        saved = mail_account(db, org.id) if (org.smtp_host, org.smtp_user) == (body.host, body.username) else None
        if saved is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter the password for this email account")
        password = saved.password
    account = MailAccount(body.host, body.port, body.username, password, formataddr((org.name, body.from_email)))
    problem = send_email(
        body.from_email, "Eunomic is connected to your email",
        f"This is a test message.\n\n{org.name} can now send escalations and team invitations from this address.\n",
        account=account,
    )
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)
    org.smtp_host, org.smtp_port, org.smtp_user, org.smtp_from = body.host, body.port, body.username, body.from_email
    org.smtp_password_enc = encrypt_password(password)
    create_audit_entry(db=db, org_id=org.id, actor_type="user", actor_id=str(current_user.id), action="org.email_connected",
                       entity_type="organization", entity_id=str(org.id), after={"host": body.host, "from": body.from_email})
    db.commit()
    return _email_status(db, org, True)


@router.delete("/email-account", response_model=dict)
def disconnect_email_account(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Forget the company's email account and its password."""
    org = _admin_org(db, current_user, current_org_id)
    org.smtp_host = org.smtp_port = org.smtp_user = org.smtp_password_enc = org.smtp_from = None
    create_audit_entry(db=db, org_id=org.id, actor_type="user", actor_id=str(current_user.id), action="org.email_disconnected",
                       entity_type="organization", entity_id=str(org.id))
    db.commit()
    return _email_status(db, org, True)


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
