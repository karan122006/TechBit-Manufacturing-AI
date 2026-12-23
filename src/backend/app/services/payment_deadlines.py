"""Payment deadline rules engine — Malaysia pilot (configurable).

Implements:
  - Payment terms parsing (Net 30, Net 60, COD, Due on Receipt, X days EOM)
  - Maximum payment period policy (configurable — Malaysian MSME good-practice defaults:
    30 days target, 60 days maximum — configurable, NOT legal compliance certification)
  - Overdue detection and ageing buckets
  - Statutory/configured deadline exceptions

All money math uses Decimal.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.money_format import money_str

# Configurable Malaysia MSME payment policy defaults (not claimed as statutory certification)
DEFAULT_MAX_PAYMENT_DAYS = 60  # Maximum payment period before flagging terms deviation
STANDARD_PAYMENT_DAYS = 30     # Standard target terms


def parse_payment_terms_days(terms: Optional[str]) -> Optional[int]:
    """Parse payment terms string to days. Supports Net X, COD, Due on Receipt, X days EOM."""
    if not terms:
        return None
    t = terms.strip().upper()

    if "COD" in t or "CASH ON DELIVERY" in t or "DUE ON RECEIPT" in t or t in ("CASH", "IMMEDIATE"):
        return 0

    # "Net 30", "N30", "30 days"
    m = re.search(r"(?:NET|N)?\s*(\d+)\s*(?:DAYS?)?", t)
    if m:
        return int(m.group(1))

    return None


def compute_due_date(invoice_date: Optional[date], terms: Optional[str]) -> Optional[date]:
    """Compute due date from invoice date and payment terms."""
    if not invoice_date:
        return None
    days = parse_payment_terms_days(terms)
    if days is None:
        return None

    if terms and "EOM" in terms.upper():
        # End of month + days
        year = invoice_date.year
        month = invoice_date.month
        if month == 12:
            last_day = date(year, 12, 31)
        else:
            last_day = date(year, month + 1, 1) - timedelta(days=1)
        return last_day + timedelta(days=days)

    return invoice_date + timedelta(days=days)


def compute_overdue_days(due_date: Optional[date], as_of: Optional[date] = None) -> int:
    """Days overdue (0 if not overdue)."""
    if not due_date:
        return 0
    today = as_of or date.today()
    return max((today - due_date).days, 0)


def ageing_bucket(overdue_days: int) -> str:
    """Classify into ageing bucket."""
    if overdue_days <= 0:
        return "current"
    if overdue_days <= 30:
        return "1-30"
    if overdue_days <= 60:
        return "31-60"
    if overdue_days <= 90:
        return "61-90"
    return "90+"


def check_payment_deadlines(
    db: Session,
    org_id: UUID,
    max_payment_days: int = DEFAULT_MAX_PAYMENT_DAYS,
    as_of: Optional[date] = None,
    create_exceptions: bool = True,
) -> dict[str, Any]:
    """Evaluate payment-deadline rules across all supplier invoices in an organization.

    Flags:
      - overdue_invoice: due date passed with unpaid balance
      - payment_terms_deviation: terms exceed configured maximum (e.g., >60 days)
    """
    from app.models.payment import PaymentRecord
    from sqlalchemy import func

    today = as_of or date.today()
    invoices = (
        db.query(Invoice)
        .filter(Invoice.org_id == org_id)
        .all()
    )

    overdue_items = []
    terms_deviations = []
    created_exc = 0
    ageing_summary = {
        "current": Decimal("0"),
        "1-30": Decimal("0"),
        "31-60": Decimal("0"),
        "61-90": Decimal("0"),
        "90+": Decimal("0"),
    }

    for inv in invoices:
        if inv.status in ("paid", "rejected"):
            continue

        # Compute remaining balance
        paid = (
            db.query(func.sum(PaymentRecord.amount))
            .filter(PaymentRecord.invoice_id == inv.id, PaymentRecord.status == "paid")
            .scalar()
        ) or Decimal("0")
        total = Decimal(str(inv.total or 0))
        remaining = max(total - Decimal(str(paid)), Decimal("0"))

        # Check terms deviation from PO payment_terms (or default if due date far out)
        days_to_due = (inv.due_date - inv.invoice_date).days if (inv.due_date and inv.invoice_date) else None
        if days_to_due is not None and days_to_due > max_payment_days:
            terms_deviations.append({
                "invoice_id": str(inv.id),
                "invoice_number": inv.invoice_number,
                "days_to_due": days_to_due,
                "max_allowed_days": max_payment_days,
                "amount": money_str(remaining),
            })
            if create_exceptions:
                # Avoid duplicate open exceptions for same invoice & category
                existing = (
                    db.query(ExceptionRecord)
                    .filter(
                        ExceptionRecord.invoice_id == inv.id,
                        ExceptionRecord.type == "contract_deviation",
                        ExceptionRecord.status == "open",
                    )
                    .first()
                )
                if not existing:
                    exc = ExceptionRecord(
                        org_id=org_id,
                        invoice_id=inv.id,
                        type="contract_deviation",
                        status="open",
                        amount_at_risk=float(remaining),
                        reason=f"Payment terms {days_to_due} days exceed policy maximum of {max_payment_days} days (Malaysia MSME pilot rule)",
                        recommended_resolution="Review payment terms with supplier or escalate to finance controller",
                        assigned_role="controller",
                        sla_due_at=datetime.now(timezone.utc) + timedelta(days=3),
                    )
                    db.add(exc)
                    created_exc += 1

        overdue_days = compute_overdue_days(inv.due_date, today)
        bucket = ageing_bucket(overdue_days)
        ageing_summary[bucket] += remaining

        if overdue_days > 0 and remaining > Decimal("0"):
            overdue_items.append({
                "invoice_id": str(inv.id),
                "invoice_number": inv.invoice_number,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "overdue_days": overdue_days,
                "ageing_bucket": bucket,
                "amount_due": money_str(remaining),
            })
            if create_exceptions:
                existing = (
                    db.query(ExceptionRecord)
                    .filter(
                        ExceptionRecord.invoice_id == inv.id,
                        ExceptionRecord.type == "overdue_invoice",
                        ExceptionRecord.status == "open",
                    )
                    .first()
                )
                if not existing:
                    exc = ExceptionRecord(
                        org_id=org_id,
                        invoice_id=inv.id,
                        type="overdue_invoice",
                        status="open",
                        amount_at_risk=float(remaining),
                        reason=f"Invoice overdue by {overdue_days} days (due {inv.due_date.isoformat()})",
                        recommended_resolution="Schedule immediate payment or request supplier payment plan",
                        assigned_role="manager",
                        sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
                    )
                    db.add(exc)
                    created_exc += 1

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="system",
        actor_id="system",
        action="payment_deadlines.checked",
        entity_type="organization",
        entity_id=str(org_id),
        before=None,
        after={
            "as_of": today.isoformat(),
            "overdue_count": len(overdue_items),
            "terms_deviation_count": len(terms_deviations),
            "exceptions_created": created_exc,
        },
        reason="Payment deadline rules evaluated",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    return {
        "as_of": today.isoformat(),
        "overdue_count": len(overdue_items),
        "overdue_invoices": overdue_items,
        "terms_deviations": terms_deviations,
        "ageing_summary": {k: money_str(v) for k, v in ageing_summary.items()},
        "exceptions_created": created_exc,
    }
