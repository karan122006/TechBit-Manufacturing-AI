"""Dashboard overview: what needs a decision, what is ready, and what Eunomic protected."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.account_token import AccountToken
from app.models.exceptions import ExceptionAction, ExceptionRecord
from app.models.goods_receipt import GoodsReceipt
from app.models.invoice import Invoice, InvoiceField
from app.models.org import Organization
from app.models.payment import PaymentRecord
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier

ZERO = Decimal("0")
TERMINAL = ("resolved", "rejected")
NEEDS_DECISION = ("exception", "extraction_review", "received", "matching", "processing")
OPEN_PO = ("issued", "open", "partially_fulfilled")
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
    from app.services.exceptions import is_serious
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

    needs = [i for i in invoices if i.status in NEEDS_DECISION]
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
        return max(payable_amount(db, i) - Decimal(str(paid_by_inv.get(i.id) or 0)), ZERO)
    overdue = [i for i in open_unpaid if i.due_date and i.due_date < today and remaining(i) > 0]
    due7 = [i for i in open_unpaid if i.due_date and today <= i.due_date <= today + timedelta(days=7) and remaining(i) > 0]

    pos = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id).all()
    open_pos = [p for p in pos if p.status in OPEN_PO]

    serious = [e for e in excs if is_serious(e)]

    return {
        "currency": "MYR",
        "serious": {"count": len(serious), "at_risk": _m(sum((Decimal(str(e.amount_at_risk or 0)) for e in serious), ZERO))},
        "charts": _charts(db, invoices, pos, open_unpaid, remaining, open_by_inv, sup_names, today),
        "records": {
            "suppliers": len(sup_names), "purchase_orders": len(pos), "open_purchase_orders": len(open_pos),
            "open_purchase_orders_amount": _m(sum((Decimal(str(p.total_amount or 0)) for p in open_pos), ZERO)),
            "goods_receipts": db.query(GoodsReceipt).filter(GoodsReceipt.org_id == org_id).count(),
        },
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


def _charts(db: Session, invoices: list[Invoice], pos: list[PurchaseOrder], open_unpaid: list[Invoice], remaining: Any,
            open_by_inv: dict[Any, list[ExceptionRecord]], sup_names: dict[Any, str], today: date) -> dict[str, Any]:
    """Series for the Overview charts (money as strings)."""
    def total(i: Invoice) -> Decimal:
        return Decimal(str(i.total or 0))

    # Last six calendar months, oldest first
    n = today.year * 12 + today.month - 1
    months = {f"{k // 12}-{k % 12 + 1:02d}": {"ordered": ZERO, "invoiced": ZERO, "paid": ZERO} for k in range(n - 5, n + 1)}

    def add(day: date | None, series: str, amount: Any) -> None:
        if day and f"{day:%Y-%m}" in months:
            months[f"{day:%Y-%m}"][series] += Decimal(str(amount or 0))

    for p in pos:
        if p.status not in ("draft", "cancelled"):
            add(p.ordered_at, "ordered", p.total_amount)
    for i in invoices:
        if i.status != "rejected":
            add(i.invoice_date, "invoiced", i.total)
    for r in db.query(PaymentRecord).filter(PaymentRecord.status == "paid",
                                            PaymentRecord.invoice_id.in_([i.id for i in invoices] or [None])).all():
        add(r.payment_date, "paid", r.amount)

    stages = {"paid": ("paid",), "approved": ("approved", "partially_paid"), "needs_decision": NEEDS_DECISION,
              "ready": ("awaiting_approval",), "rejected": ("rejected",)}
    by_stage = {k: [i for i in invoices if i.status in v] for k, v in stages.items()}

    due = {k: [0, ZERO] for k in ("overdue", "due_7", "due_30", "later", "no_date")}
    for i in open_unpaid:
        left = remaining(i)
        if left <= 0:
            continue
        days = (i.due_date - today).days if i.due_date else None
        k = "no_date" if days is None else "overdue" if days < 0 else "due_7" if days <= 7 else "due_30" if days <= 30 else "later"
        due[k][0] += 1
        due[k][1] += left

    spend: Counter = Counter()
    for i in invoices:
        if i.status != "rejected":
            spend[sup_names.get(i.supplier_id) or "Unverified supplier"] += total(i)
    risk: Counter = Counter()
    for es in open_by_inv.values():
        for e in es:
            risk[CATEGORY.get(e.type, e.type)] += Decimal(str(e.amount_at_risk or 0))

    return {
        "monthly": [{"month": k, **{s: _m(a) for s, a in v.items()}} for k, v in months.items()],
        "by_stage": [{"key": k, "count": len(v), "amount": _m(sum((total(i) for i in v), ZERO))} for k, v in by_stage.items()],
        "due": [{"key": k, "count": c, "amount": _m(a)} for k, (c, a) in due.items()],
        "top_suppliers": [{"label": k, "amount": _m(a)} for k, a in spend.most_common(6) if a > 0],
        "at_risk": [{"label": k, "amount": _m(a)} for k, a in risk.most_common() if a > 0],
    }


def build_notifications(db: Session, org_id: UUID, user_id: UUID) -> dict[str, dict[str, Any]]:
    """Open to-dos per menu section: {section: {count, text}}. Sections with nothing to do are left out."""
    today = date.today()
    inv = dict(db.query(Invoice.status, func.count()).filter(Invoice.org_id == org_id).group_by(Invoice.status).all())
    needs = sum(inv.get(s, 0) for s in NEEDS_DECISION)
    ready = inv.get("awaiting_approval", 0)
    po = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id)
    drafts = po.filter(PurchaseOrder.status == "draft").count()
    open_pos = po.filter(PurchaseOrder.status.in_(OPEN_PO))
    late = open_pos.filter(PurchaseOrder.delivery_date < today).count()
    incomplete = db.query(Supplier).filter(
        Supplier.org_id == org_id, Supplier.is_active.is_(True),
        (func.coalesce(Supplier.tax_id, "") == "") | (func.coalesce(Supplier.bank_last4, "") == ""),
    ).count()
    invites = db.query(AccountToken).filter(
        AccountToken.org_id == org_id, AccountToken.purpose == "invite", AccountToken.used_at.is_(None),
        AccountToken.expires_at > datetime.now(timezone.utc),
    ).with_entities(AccountToken.user_id).distinct().count()
    no_tin = db.query(Organization).filter(Organization.id == org_id, func.coalesce(Organization.tax_id, "") == "").count()

    mine = db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id, ExceptionRecord.escalated_to_id == user_id,
                                            ExceptionRecord.status.notin_(TERMINAL)).count()

    from app.services.mailer import mail_account

    items = {
        "integrations": (int(mail_account(db, org_id) is None), "email account to connect: messages are not being sent"),
        "mine": (mine, "problems escalated to you"),
        "dashboard": (needs + ready, "invoices waiting for a decision or approval"),
        "review": (ready + inv.get("extraction_review", 0), "invoices to review or approve"),
        "exceptions": (db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id,
                                                        ExceptionRecord.status.notin_(TERMINAL)).count(), "open exceptions"),
        "payments": (inv.get("approved", 0) + inv.get("partially_paid", 0), "approved invoices to pay"),
        "invoices": (needs, "invoices with a problem or not checked yet"),
        "purchase-orders": (drafts + late, "drafts to issue or orders past their delivery date"),
        "goods-receipts": (open_pos.count(), "orders still waiting for goods"),
        "suppliers": (incomplete, "suppliers missing a tax ID or bank account"),
        "matching": (inv.get("received", 0), "invoices not matched yet"),
        "team": (invites + no_tin, "pending invitations or missing company tax number"),
    }
    return {k: {"count": c, "text": t} for k, (c, t) in items.items() if c}
