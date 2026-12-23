"""Payment tracking routes (Phase 4) — NO actual bank execution."""
from datetime import date
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.services.payments import get_payment_calendar, list_payments, record_payment
from app.services.money_format import money_str

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
def record_payment_route(
    invoice_id: UUID,
    amount: Decimal,
    currency: str = "MYR",
    payment_date: Optional[date] = None,
    payment_status: str = Query(default="paid", alias="status"),
    method: Optional[str] = None,
    reference: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Record a payment against an invoice (tracking only, no bank transfer)."""
    try:
        payment = record_payment(
            db=db,
            invoice_id=invoice_id,
            org_id=current_org_id,
            amount=amount,
            currency=currency,
            payment_date=payment_date,
            status=payment_status,
            method=method,
            reference=reference,
            actor_id=current_user.id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    return {
        "id": str(payment.id),
        "invoice_id": str(payment.invoice_id),
        "amount": money_str(payment.amount),
        "currency": payment.currency,
        "payment_date": payment.payment_date.isoformat() if payment.payment_date else None,
        "status": payment.status,
        "method": payment.method,
        "reference": payment.reference,
    }


@router.get("", response_model=List[dict])
def list_payments_route(
    invoice_id: Optional[UUID] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List payments for the organization."""
    payments = list_payments(db, current_org_id, invoice_id=invoice_id)
    return [
        {
            "id": str(p.id),
            "invoice_id": str(p.invoice_id),
            "amount": money_str(p.amount),
            "currency": p.currency,
            "payment_date": p.payment_date.isoformat() if p.payment_date else None,
            "status": p.status,
            "method": p.method,
            "reference": p.reference,
        }
        for p in payments
    ]


@router.get("/calendar", response_model=List[dict])
def payment_calendar_route(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Payment calendar showing upcoming obligations."""
    return get_payment_calendar(db, current_org_id, start_date=start_date, end_date=end_date)
