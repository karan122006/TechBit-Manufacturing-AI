"""Exception management routes (Phase 4)."""
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.exceptions import ExceptionRecord
from app.services.money_format import money_str
from app.services.exceptions import (
    get_exception, get_exception_history, list_exceptions, perform_exception_action,
)

router = APIRouter(prefix="/exceptions", tags=["exceptions"])


@router.get("", response_model=List[dict])
def list_exceptions_route(
    status: Optional[str] = None,
    exc_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List exceptions for the organization."""
    exs = list_exceptions(db, current_org_id, status=status, exc_type=exc_type)
    return [_exception_to_dict(e) for e in exs]


@router.get("/{exception_id}", response_model=dict)
def get_exception_route(
    exception_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get exception details."""
    ex = get_exception(db, exception_id, current_org_id)
    if not ex:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exception not found",
        )
    return _exception_to_dict(ex)


@router.get("/{exception_id}/history", response_model=List[dict])
def get_exception_history_route(
    exception_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get action history for an exception."""
    ex = get_exception(db, exception_id, current_org_id)
    if not ex:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exception not found",
        )
    history = get_exception_history(db, exception_id, current_org_id)
    return [
        {
            "id": str(h.id),
            "action": h.action,
            "actor_id": str(h.actor_id),
            "actor_role": h.actor_role,
            "comment": h.comment,
            "pay_amount": money_str(h.pay_amount),
            "hold_amount": money_str(h.hold_amount),
            "decided_at": h.decided_at.isoformat() if h.decided_at else None,
        }
        for h in history
    ]


@router.post("/{exception_id}/actions", response_model=dict)
def perform_action_route(
    exception_id: UUID,
    action: str,
    comment: Optional[str] = None,
    pay_amount: Optional[Decimal] = None,
    hold_amount: Optional[Decimal] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Perform one-click action on an exception."""
    ex = get_exception(db, exception_id, current_org_id)
    if not ex:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exception not found",
        )

    from app.models.user import UserMembership
    membership = db.query(UserMembership).filter(
        UserMembership.user_id == current_user.id,
        UserMembership.org_id == current_org_id,
    ).first()
    actor_role = membership.role if membership else current_user.role

    try:
        ea = perform_exception_action(
            db=db,
            exception=ex,
            actor_id=current_user.id,
            actor_role=actor_role,
            action=action,
            comment=comment,
            pay_amount=pay_amount,
            hold_amount=hold_amount,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    return {
        "id": str(ea.id),
        "exception_id": str(ea.exception_id),
        "action": ea.action,
        "status": ex.status,
        "decided_at": ea.decided_at.isoformat() if ea.decided_at else None,
    }


def _exception_to_dict(e: ExceptionRecord) -> dict:
    return {
        "id": str(e.id),
        "org_id": str(e.org_id),
        "invoice_id": str(e.invoice_id),
        "type": e.type,
        "status": e.status,
        "amount_at_risk": money_str(e.amount_at_risk or 0),
        "reason": e.reason,
        "recommended_resolution": e.recommended_resolution,
        "assigned_to": str(e.assigned_to) if e.assigned_to else None,
        "assigned_role": e.assigned_role,
        "sla_due_at": e.sla_due_at.isoformat() if e.sla_due_at else None,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "resolved_at": e.resolved_at.isoformat() if e.resolved_at else None,
    }
