"""Dashboard overview: what needs a decision, what is ready, and what TechBit protected."""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionAction, ExceptionRecord
from app.models.invoice import Invoice, InvoiceField
from app.models.payment import PaymentRecord
from app.models.supplier import Supplier

ZERO = Decimal("0")
TERMINAL = ("resolved", "rejected")
CATEGORY = {
    "duplicate_invoice": "Duplicate invoices",
    "incorrect_tax": "Tax errors",
    "qty_mismatch": "Billed more than received", "missing_grn": "Billed more than received", "failed_quality": "Billed more than received",
    "price_mismatch": "Price above PO",
    "unknown_supplier": "Supplier or bank risk", "supplier_mismatch": "Supplier or bank risk", "bank_detail_change": "Supplier or bank risk",
    "missing_po": "No purchase order", "contract_deviation": "Terms differ from PO",
    "extraction_uncertainty": "Unclear reads checked by a person",
}


def _m(v: Decimal) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.01")))


def build_overview(db: Session, org_id: UUID) -> dict[str, Any]:
    from app.services.payments import payable_amount

    invoices = db.query(Invoice).filter(Invoice.org_id == org_id).all()
    by_id = {i.id: i for i in invoices}
    sup_names = {s.id: s.display_name for s in db.query(Supplier).filter(Supplier.org_id == org_id).all()}
    excs = db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id).all()
    open_by_inv: dict[Any, list[ExceptionRecord]] = {}
    for e in excs:
        if e.status not in TERMINAL:
            open_by_inv.setdefault(e.invoice_id, []).append(e)
    ever_exc = {e.invoice_id for e in excs}
    paid_by_inv = dict(
        db.query(PaymentRecord.invoice_id, func.sum(PaymentRecord.amount))
        .filter(PaymentRecord.status == "paid", PaymentRecord.invoice_id.in_(list(by_id) or [None]))
        .group_by(PaymentRecord.invoice_id).all()
    )
    pending_fields = Counter(
        f.invoice_id for f in db.query(InvoiceField).filter(InvoiceField.invoice_id.in_(list(by_id) or [None]),
                                                            InvoiceField.validation_status == "pending_review").all()
    )

    def row(inv: Invoice) -> dict[str, Any]:
        opens = open_by_inv.get(inv.id, [])
        risk = sum((Decimal(str(e.amount_at_risk or 0)) for e in opens), ZERO)
        if opens:
            top = max(opens, key=lambda e: Decimal(str(e.amount_at_risk or 0)))
            reason = top.reason
        elif pending_fields.get(inv.id):
            reason = f"{pending_fields[inv.id]} value(s) to confirm"
        else:
            reason = "Ready for approval"
        return {"id": str(inv.id), "number": inv.invoice_number, "supplier": sup_names.get(inv.supplier_id) or "Unverified supplier",
                "total": _m(Decimal(str(inv.total or 0))), "currency": inv.currency, "status": inv.status,
                "reason": reason[:160], "at_risk": _m(risk), "due_date": str(inv.due_date) if inv.due_date else None}

    needs = [i for i in invoices if i.status in ("exception", "extraction_review", "received", "matching", "processing")]
    ready = [i for i in invoices if i.status == "awaiting_approval"]
    approved = [i for i in invoices if i.status in ("approved", "partially_paid")]
    needs.sort(key=lambda i: -sum((Decimal(str(e.amount_at_risk or 0)) for e in open_by_inv.get(i.id, [])), Decimal(str(i.total or 0)) / 1000))
    ready.sort(key=lambda i: (i.due_date or date.max))

    approved_to_pay = sum((max(payable_amount(db, i) - Decimal(str(paid_by_inv.get(i.id) or 0)), ZERO) for i in approved), ZERO)
    held = Decimal(str(
        db.query(func.coalesce(func.sum(ExceptionAction.hold_amount), 0))
        .join(ExceptionRecord, ExceptionRecord.id == ExceptionAction.exception_id)
        .filter(ExceptionRecord.org_id == org_id, ExceptionAction.action == "accept_partial").scalar() or 0
    ))
    rejected_value = sum((Decimal(str(i.total or 0)) for i in invoices if i.status == "rejected"), ZERO)
    under_review = sum((Decimal(str(e.amount_at_risk or 0)) for es in open_by_inv.values() for e in es), ZERO)

    caught = Counter(CATEGORY.get(e.type, e.type) for e in excs)
    reached = [i for i in invoices if i.status in ("awaiting_approval", "approved", "partially_paid", "paid")]
    clean = [i for i in reached if i.id not in ever_exc]

    today = date.today()
    open_unpaid = [i for i in invoices if i.status not in ("paid", "rejected")]
    def remaining(i: Invoice) -> Decimal:
        return max(Decimal(str(i.total or 0)) - Decimal(str(paid_by_inv.get(i.id) or 0)), ZERO)
    overdue = [i for i in open_unpaid if i.due_date and i.due_date < today and remaining(i) > 0]
    due7 = [i for i in open_unpaid if i.due_date and today <= i.due_date <= today + timedelta(days=7) and remaining(i) > 0]

    return {
        "currency": "MYR",
        "needs_decision": {"count": len(needs), "amount": _m(sum((Decimal(str(i.total or 0)) for i in needs), ZERO)),
                            "at_risk": _m(under_review), "items": [row(i) for i in needs[:6]]},
        "ready_to_approve": {"count": len(ready), "amount": _m(sum((Decimal(str(i.total or 0)) for i in ready), ZERO)),
                             "items": [row(i) for i in ready[:5]]},
        "approved_to_pay": {"count": len(approved), "amount": _m(approved_to_pay)},
        "protected": {"total": _m(held + rejected_value), "held_back": _m(held), "rejected": _m(rejected_value),
                      "under_review": _m(under_review)},
        "caught": [{"label": k, "count": v} for k, v in caught.most_common()],
        "clean_rate": {"cleared": len(clean), "of": len(reached),
                       "pct": round(len(clean) / len(reached) * 100, 1) if reached else None},
        "payments": {"overdue_count": len(overdue), "overdue_amount": _m(sum((remaining(i) for i in overdue), ZERO)),
                     "due_7_count": len(due7), "due_7_amount": _m(sum((remaining(i) for i in due7), ZERO))},
        "invoices_total": len(invoices),
    }
