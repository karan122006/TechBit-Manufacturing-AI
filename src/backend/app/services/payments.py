"""Payment tracking service (Phase 4) — NO actual bank execution."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionAction, ExceptionRecord
from app.models.invoice import Invoice
from app.models.payment import PaymentRecord
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.exceptions import INV_PARTIALLY_PAID, INV_PAID
from app.services.invoice_status import INV_PAID, INV_PARTIALLY_PAID, set_invoice_status  # noqa: F401


def held_amount(db: Session, invoice_id: UUID) -> Decimal:
    """Amount a person decided to hold back on this invoice (accept_partial with a hold)."""
    held = (
        db.query(func.coalesce(func.sum(ExceptionAction.hold_amount), 0))
        .join(ExceptionRecord, ExceptionRecord.id == ExceptionAction.exception_id)
        .filter(ExceptionRecord.invoice_id == invoice_id, ExceptionAction.action == "accept_partial")
        .scalar()
    )
    return Decimal(str(held or 0))


def payable_amount(db: Session, invoice: Invoice) -> Decimal:
    """Invoice total minus any held amount: the most that may ever be paid on this invoice."""
    return max(Decimal("0"), Decimal(str(invoice.total or 0)) - held_amount(db, invoice.id))


def record_payment(
    db: Session,
    invoice_id: UUID,
    org_id: UUID,
    amount: float,
    currency: str = "MYR",
    payment_date: date = None,
    status: str = "paid",
    method: Optional[str] = None,
    reference: Optional[str] = None,
    actor_id: Optional[UUID] = None,
) -> PaymentRecord:
    """Record a payment against an invoice (tracking only — no bank transfer).

    Validates:
      - Positive amount (cannot be zero or negative)
      - Invoice exists in this organization
      - Invoice is approved or partially_paid (not rejected / not in exception)
      - No open or escalated exceptions
      - Cumulative payments do not exceed invoice total (no overpayment)
    """
    if payment_date is None:
        payment_date = date.today()

    # Lock first: the balance check below must see every payment committed before this one,
    # or two simultaneous payments can both pass it and overpay the invoice.
    from app.services.row_locks import lock_invoice
    lock_invoice(db, invoice_id)
    invoice = (
        db.query(Invoice)
        .filter(Invoice.id == invoice_id, Invoice.org_id == org_id)
        .first()
    )
    if not invoice:
        raise ValueError("Invoice not found in this organization")
    db.refresh(invoice)

    # Validate payment amount
    amount_dec = Decimal(str(amount))
    if amount_dec <= Decimal("0"):
        raise ValueError("Payment amount must be greater than zero")

    if status not in ("scheduled", "paid"):
        raise ValueError("Invalid payment status. Allowed: scheduled, paid")

    # Invoice must be approved or partially paid
    if invoice.status not in ("approved", "partially_paid"):
        raise ValueError(
            f"Cannot record payment: invoice status is '{invoice.status}'. "
            "Invoice must be approved or partially_paid."
        )

    # Check for open exceptions that block payment
    open_exceptions = (
        db.query(ExceptionRecord)
        .filter(
            ExceptionRecord.invoice_id == invoice_id,
            ExceptionRecord.status.in_(["open", "escalated"]),
        )
        .all()
    )
    if open_exceptions:
        raise ValueError(
            "Cannot record payment: invoice has open exceptions that must be resolved first"
        )

    # Check invoice total and overpayment (for 'paid' status)
    inv_total = Decimal(str(invoice.total or 0))
    if invoice.total is None or inv_total <= Decimal("0"):
        raise ValueError("Cannot record payment: invoice total is missing or invalid")

    if currency != invoice.currency:
        raise ValueError(
            f"Payment currency {currency} does not match invoice currency {invoice.currency}"
        )

    existing_paid = get_invoice_payments_total(db, invoice_id)
    payable = payable_amount(db, invoice)
    held = inv_total - payable
    if status == "paid":
        remaining = payable - existing_paid
        if amount_dec > remaining + Decimal("0.01"):
            raise ValueError(
                f"Payment amount {amount_dec} exceeds remaining balance {remaining} "
                f"(invoice total {inv_total}, already paid {existing_paid}"
                + (f", held back {held}" if held > 0 else "") + ")"
            )

    payment = PaymentRecord(
        invoice_id=invoice_id,
        amount=amount_dec,
        currency=currency,
        payment_date=payment_date,
        status=status,
        method=method,
        reference=reference,
        created_by=actor_id,
    )
    db.add(payment)
    db.flush()

    # Update invoice status based on total paid
    total_paid = get_invoice_payments_total(db, invoice_id)
    if status == "paid":
        if total_paid >= payable - Decimal("0.01"):
            set_invoice_status(invoice, INV_PAID)
        elif total_paid > Decimal("0"):
            set_invoice_status(invoice, INV_PARTIALLY_PAID)

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="payment.recorded",
        entity_type="payment",
        entity_id=str(payment.id),
        before=None,
        after={
            "invoice_id": str(invoice_id),
            "amount": amount,
            "currency": currency,
            "status": status,
            "invoice_status": invoice.status,
        },
        reason=f"Payment recorded for invoice {invoice.invoice_number} (no bank transfer)",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(payment)
    return payment


def get_invoice_payments_total(db: Session, invoice_id: UUID) -> Decimal:
    """Get sum of all 'paid' payments for an invoice."""
    result = (
        db.query(func.sum(PaymentRecord.amount))
        .filter(PaymentRecord.invoice_id == invoice_id, PaymentRecord.status == "paid")
        .scalar()
    )
    return Decimal(str(result or 0))


def list_payments(
    db: Session,
    org_id: UUID,
    invoice_id: Optional[UUID] = None,
) -> list[PaymentRecord]:
    """List payments for an organization."""
    query = db.query(PaymentRecord).join(Invoice, PaymentRecord.invoice_id == Invoice.id).filter(
        Invoice.org_id == org_id
    )
    if invoice_id:
        query = query.filter(PaymentRecord.invoice_id == invoice_id)
    return query.order_by(PaymentRecord.payment_date.desc()).all()


def get_payment_calendar(
    db: Session,
    org_id: UUID,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Get payment calendar showing upcoming obligations and scheduled payments."""
    from sqlalchemy import or_

    # Get invoices with due dates
    query = db.query(Invoice).filter(Invoice.org_id == org_id, Invoice.due_date.is_not(None))
    if start_date:
        query = query.filter(Invoice.due_date >= start_date)
    if end_date:
        query = query.filter(Invoice.due_date <= end_date)

    invoices = query.all()
    calendar_items = []

    for inv in invoices:
        paid = get_invoice_payments_total(db, inv.id)
        total = Decimal(str(inv.total or 0))
        remaining = max(total - paid, Decimal("0"))
        if remaining > Decimal("0"):
            calendar_items.append({
                "type": "invoice_due",
                "invoice_id": str(inv.id),
                "invoice_number": inv.invoice_number,
                "due_date": inv.due_date.isoformat(),
                "total": float(total),
                "paid": float(paid),
                "remaining": float(remaining),
                "status": inv.status,
            })

    return sorted(calendar_items, key=lambda x: x["due_date"])
