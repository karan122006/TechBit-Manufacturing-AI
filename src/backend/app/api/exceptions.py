"""Exception management routes (Phase 4)."""
from decimal import Decimal
from typing import Any, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Body, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org, member_role
from app.models.exceptions import ExceptionRecord
from app.services.money_format import money_str
from app.services.exceptions import (
    escalate_exception, get_exception, get_exception_history, is_serious, list_exceptions, perform_exception_action,
)

router = APIRouter(prefix="/exceptions", tags=["exceptions"])


@router.get("", response_model=List[dict])
def list_exceptions_route(
    status: Optional[str] = None,
    exc_type: Optional[str] = None,
    type: Optional[str] = None,
    invoice_id: Optional[UUID] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List exceptions for the organization (optional status, type/exc_type, invoice_id filters)."""
    exs = list_exceptions(db, current_org_id, status=status, exc_type=exc_type or type, invoice_id=invoice_id)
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
    action: Optional[str] = None,
    comment: Optional[str] = None,
    pay_amount: Optional[Decimal] = None,
    hold_amount: Optional[Decimal] = None,
    payload: Optional[dict] = Body(default=None),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Perform an action on an exception (accepts query params or JSON body)."""
    body = payload or {}
    eff_action = action or body.get("action")
    if not eff_action:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="action is required")
    if eff_action == "escalate":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose who to escalate to (use /escalate)")
    eff_comment = comment if comment is not None else body.get("comment")
    eff_pay = pay_amount if pay_amount is not None else body.get("pay_amount")
    eff_hold = hold_amount if hold_amount is not None else body.get("hold_amount")
    try:
        if eff_pay is not None and not isinstance(eff_pay, Decimal):
            eff_pay = Decimal(str(eff_pay))
        if eff_hold is not None and not isinstance(eff_hold, Decimal):
            eff_hold = Decimal(str(eff_hold))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid decimal amount")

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
            action=eff_action,
            comment=eff_comment,
            pay_amount=eff_pay,
            hold_amount=eff_hold,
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


class EscalateIn(BaseModel):
    kind: Literal["team", "supplier", "other"]
    issue: str = Field(min_length=1, max_length=4000)
    fix: str = Field(min_length=1, max_length=4000)
    subject: Optional[str] = Field(default=None, max_length=200)
    priority: Optional[Literal["high", "medium", "low"]] = None
    user_id: Optional[UUID] = None
    name: Optional[str] = Field(default=None, max_length=255)
    email: Optional[EmailStr] = None


@router.post("/{exception_id}/escalate", response_model=dict)
def escalate_route(
    exception_id: UUID,
    payload: EscalateIn,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Hand the exception to a teammate or someone outside, and email them the issue and what to fix."""
    ex = get_exception(db, exception_id, current_org_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exception not found")
    try:
        return escalate_exception(db, ex, current_user, member_role(db, current_user, current_org_id), **payload.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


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
        "escalated_to_id": str(e.escalated_to_id) if e.escalated_to_id else None,
        "escalated_to_name": e.escalated_to_name,
        "priority": e.priority,
        "serious": is_serious(e),
        "sla_due_at": e.sla_due_at.isoformat() if e.sla_due_at else None,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "resolved_at": e.resolved_at.isoformat() if e.resolved_at else None,
    }
