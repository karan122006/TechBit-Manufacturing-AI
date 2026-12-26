"""TechBit staff only: every company's subscription, and recording payments while billing is manual."""
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.org import Organization
from app.models.user import User, UserMembership
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.subscription import record_payment, status as sub_status

router = APIRouter(prefix="/platform", tags=["platform"])


def require_staff(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_superuser:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="TechBit staff only")
    return current_user


@router.get("/companies", response_model=list)
def list_companies(db: Session = Depends(get_db), staff: User = Depends(require_staff)):
    out = []
    for org in db.query(Organization).order_by(Organization.created_at).all():
        admins = (
            db.query(User.email)
            .join(UserMembership, UserMembership.user_id == User.id)
            .filter(UserMembership.org_id == org.id, UserMembership.role == "admin")
            .all()
        )
        out.append({"id": str(org.id), "name": org.name, "created_at": org.created_at.isoformat(),
                    "admins": [a[0] for a in admins], **sub_status(org)})
    return out


@router.post("/companies/{org_id}/payments", response_model=dict)
def add_payment(org_id: UUID, body: dict, db: Session = Depends(get_db), staff: User = Depends(require_staff)):
    """Record a payment received (bank transfer, FPX, card) and extend paid-until by whole months."""
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    months = int(body.get("months") or 1)
    reference = str(body.get("reference") or "").strip()
    if not reference:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A payment reference is required")
    before = org.paid_until.isoformat() if org.paid_until else None
    try:
        result = record_payment(db, org, months)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    create_audit_entry(
        db=db, org_id=org.id, actor_type="user", actor_id=str(staff.id), action="subscription.payment_recorded",
        entity_type="organization", entity_id=str(org.id), before={"paid_until": before},
        after={"paid_until": result["paid_until"], "months": months, "reference": reference,
               "amount": str(body.get("amount") or "")},
        reason="Subscription payment recorded by TechBit", prev_hash=get_last_audit_hash(db, org.id), hash_value="",
    )
    db.commit()
    return result


@router.post("/companies/{org_id}/cancel", response_model=dict)
def cancel(org_id: UUID, db: Session = Depends(get_db), staff: User = Depends(require_staff)):
    """Stop the subscription: the company becomes read-only; no data is removed."""
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    org.subscription_status = "cancelled"
    db.commit()
    return sub_status(org)
