"""Dashboard KPI routes (Phase 5 / Step 3)."""
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.models.payment import PaymentRecord
from app.models.purchase_order import PurchaseOrder
from app.services.money_format import money_str

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/kpis", response_model=dict)
def get_dashboard_kpis(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Compute live KPIs from database. Money returned as strings."""
    invoices = db.query(Invoice).filter(Invoice.org_id == current_org_id).all()

    total_ap = Decimal("0")
    approved_total = Decimal("0")
    awaiting_approval = 0
    overdue_count = 0
    overdue_amount = Decimal("0")
    due_7 = Decimal("0")
    due_30 = Decimal("0")
    due_7_count = 0
    due_30_count = 0
    today = date.today()
    seven_days = today + timedelta(days=7)
    thirty_days = today + timedelta(days=30)

    for inv in invoices:
        total = Decimal(str(inv.total or 0))
        paid = (
            db.query(func.sum(PaymentRecord.amount))
            .filter(PaymentRecord.invoice_id == inv.id, PaymentRecord.status == "paid")
            .scalar()
        ) or Decimal("0")
        remaining = max(total - Decimal(str(paid)), Decimal("0"))

        if inv.status not in ("paid", "rejected"):
            total_ap += remaining

        if inv.status == "approved":
            approved_total += remaining

        if inv.status in ("awaiting_approval", "approved"):
            awaiting_approval += 1

        if inv.due_date and inv.due_date < today and remaining > Decimal("0") and inv.status not in ("paid", "rejected"):
            overdue_count += 1
            overdue_amount += remaining

        if inv.due_date and today <= inv.due_date <= seven_days and remaining > Decimal("0"):
            due_7 += remaining
            due_7_count += 1
        if inv.due_date and today <= inv.due_date <= thirty_days and remaining > Decimal("0"):
            due_30 += remaining
            due_30_count += 1

    open_excs = db.query(ExceptionRecord).filter(
        ExceptionRecord.org_id == current_org_id,
        ExceptionRecord.status.in_(("open", "escalated")),
    ).all()
    open_exc_count = len(open_excs)
    amount_at_risk = sum((Decimal(str(e.amount_at_risk or 0)) for e in open_excs), Decimal("0"))

    pos = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == current_org_id).all()
    po_commitments = sum(
        (Decimal(str(p.total_amount or 0)) for p in pos if p.status in ("issued", "open", "partially_fulfilled")),
        Decimal("0"),
    )

    matched_invoices = (
        db.query(Invoice)
        .filter(Invoice.org_id == current_org_id, Invoice.status.in_(["matched", "approved", "paid"]))
        .count()
    )
    total_invoices = len(invoices)
    auto_rate = (matched_invoices / total_invoices * 100) if total_invoices > 0 else 0

    return {
        "total_ap": money_str(total_ap),
        "approved_total": money_str(approved_total),
        "overdue_amount": money_str(overdue_amount),
        "due_in_7_days": money_str(due_7),
        "due_in_30_days": money_str(due_30),
        "due_in_7_count": due_7_count,
        "due_in_30_count": due_30_count,
        "upcoming_obligations": money_str(due_7),
        "amount_at_risk": money_str(amount_at_risk),
        "awaiting_approval_count": awaiting_approval,
        "open_exceptions": open_exc_count,
        "overdue_invoices": overdue_count,
        "po_commitments": money_str(po_commitments),
        "total_invoices": total_invoices,
        "auto_processing_rate": round(auto_rate, 1),
    }


@router.get("/overview", response_model=dict)
def get_dashboard_overview(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Decision queue, money protected and problems caught (money as strings)."""
    from app.services.dashboard_overview import build_overview
    return build_overview(db, current_org_id)


@router.get("/notifications", response_model=dict)
def get_notifications(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Open to-do counts for the menu badges."""
    from app.services.dashboard_overview import build_notifications
    return build_notifications(db, current_org_id, current_user.id)
