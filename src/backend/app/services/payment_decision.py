"""The payment decision for one invoice: what it claims, what we know, what we pay.

``build_decision`` assembles, for the Review screen, the invoice's lines beside the PO, goods
received/accepted and the payable amount, the control checks, the fields still uncertain, and a
recommendation (pay in full, pay part and hold the rest, hold, confirm fields first, or run checks).
It reads what matching and the controls already decided (MatchResult / MatchLineResult /
ExceptionRecord); it does not re-decide anything. ``decide`` carries out the chosen action through
the existing workflow and exception actions, so every rule (roles, limits, locks, audit) still applies.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice, InvoiceField, InvoiceLine
from app.models.matching import MatchLineResult, MatchResult
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier

ZERO = Decimal("0")
CENT = Decimal("0.01")
MATCH_EXCEPTION_TYPES = {"price_mismatch", "qty_mismatch"}
TERMINAL = ("resolved", "rejected")


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


def _c(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def _s(v: Optional[Decimal]) -> Optional[str]:
    return None if v is None else str(_c(Decimal(str(v))))


def _money(cur: Optional[str], v: Any) -> str:
    """Money as people read it: RM 6,600.00 (other currencies by code)."""
    sym = "RM" if (cur or "MYR") == "MYR" else cur
    return f"{sym} {_c(_d(v)):,.2f}"


def _latest_fields(db: Session, invoice_id: UUID) -> dict[str, InvoiceField]:
    latest: dict[str, InvoiceField] = {}
    for f in sorted(db.query(InvoiceField).filter(InvoiceField.invoice_id == invoice_id).all(), key=lambda x: (x.field, x.version)):
        latest[f.field] = f
    return latest


def _hold_totals(inv: Invoice, hold_subtotal: Decimal) -> tuple[Decimal, Decimal]:
    """(pay_total, hold_total): the held part carries its share of tax."""
    total = _d(inv.total)
    sub = _d(inv.subtotal)
    ratio = (_d(inv.tax) / sub) if sub > 0 else ZERO
    hold_total = _c(hold_subtotal * (1 + ratio))
    hold_total = min(hold_total, total)
    return _c(total - hold_total), hold_total


def build_decision(db: Session, inv: Invoice, role: Optional[str] = None) -> dict[str, Any]:
    from app.services.exceptions import APPROVAL_LIMITS

    sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == inv.po_id).first() if inv.po_id else None
    match = db.query(MatchResult).filter(MatchResult.invoice_id == inv.id).first()
    mlines = {m.invoice_line_id: m for m in db.query(MatchLineResult).filter(MatchLineResult.match_result_id == match.id).all()} if match else {}
    excs = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv.id).all()
    open_excs = [e for e in excs if e.status not in TERMINAL]
    open_types = {e.type for e in open_excs}
    fields = _latest_fields(db, inv.id)
    uncertain = [
        {"field": f.field, "value": f.value, "confidence": str(f.confidence), "source": f.source, "bbox": f.bbox}
        for f in fields.values()
        if f.source != "human" and (f.validation_status == "pending_review" or _d(f.confidence) < Decimal("0.75"))
    ]

    # --- Lines: claimed vs ordered vs received/accepted vs payable --------------------------------
    lines_out = []
    received_sub = ZERO
    payable_sub = ZERO
    po_sub = ZERO
    for ln in db.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.line_no).all():
        qty, price, amount = _d(ln.qty), _d(ln.unit_price), _d(ln.amount)
        pol = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.id == ln.po_line_id).first() if ln.po_line_id else None
        m = mlines.get(ln.id)
        entry: dict[str, Any] = {
            "line_no": ln.line_no, "description": ln.description, "sku": ln.sku, "uom": ln.uom,
            "invoice": {"qty": str(qty), "unit_price": str(price), "amount": _s(amount)},
            "po": None, "received": None, "payable": None, "status": "not_checked", "note": None,
        }
        if pol is not None:
            entry["po"] = {"qty": str(_d(pol.qty_ordered)), "unit_price": str(_d(pol.unit_price)), "amount": _s(_d(pol.amount))}
            po_sub += _d(pol.amount)
        if m is not None:
            hold = _d(m.hold_amount)
            pay_amount = _c(amount - hold)
            pay_unit = _d(m.expected_unit_price) if m.verdict == "price_variance" and m.expected_unit_price is not None else price
            pay_qty = (pay_amount / pay_unit).quantize(Decimal("0.001")) if pay_unit > 0 else ZERO
            accepted = _d(m.accepted_qty) if m.accepted_qty is not None else None
            entry["received"] = {
                "received_qty": str(_d(m.grn_qty)) if m.grn_qty is not None else None,
                "accepted_qty": str(accepted) if accepted is not None else None,
            }
            entry["payable"] = {"qty": str(pay_qty.normalize()), "unit_price": str(pay_unit), "amount": _s(pay_amount), "hold": _s(hold)}
            entry["status"] = m.verdict
            entry["note"] = m.note
            payable_sub += pay_amount
            received_sub += _c(min(qty, accepted) * price) if accepted is not None else ZERO
        lines_out.append(entry)

    hold_sub = _d(match.amount_at_risk) if match else ZERO
    pay_total, hold_total = _hold_totals(inv, hold_sub)
    sub = _d(inv.subtotal)
    ratio = (_d(inv.tax) / sub) if sub > 0 else ZERO

    # --- Checks ------------------------------------------------------------------------------------
    def exc_detail(types: set[str]) -> Optional[str]:
        hit = next((e for e in open_excs if e.type in types), None)
        return hit.reason if hit else None

    checked = match is not None
    tax_detail = "Tax amount and rate checked"
    if inv.tax_rate is not None and inv.subtotal is not None:
        rate_pct = (_d(inv.tax_rate) * 100).normalize()
        tax_detail = f"{inv.tax_country or 'MY'} tax {rate_pct}% on {_money(inv.currency, sub)} = {_money(inv.currency, inv.tax)}"
    checks = [
        {"key": "supplier", "label": "Supplier is who they say",
         "ok": not ({"unknown_supplier", "supplier_mismatch"} & open_types) and sup is not None,
         "detail": exc_detail({"unknown_supplier", "supplier_mismatch"}) or (
             f"{sup.display_name}" + (f" · SST {sup.sst_number}" if sup and sup.sst_number else "") + " matches supplier master" if sup else "Supplier not linked")},
        {"key": "bank", "label": "Bank account unchanged", "ok": "bank_detail_change" not in open_types,
         "detail": exc_detail({"bank_detail_change"}) or (f"Account ending {sup.bank_last4} on file" if sup and sup.bank_last4 else "No bank change detected")},
        {"key": "tax", "label": "Tax is right", "ok": "incorrect_tax" not in open_types, "detail": exc_detail({"incorrect_tax"}) or tax_detail},
        {"key": "duplicate", "label": "Not a duplicate", "ok": "duplicate_invoice" not in open_types and inv.duplicate_of is None,
         "detail": exc_detail({"duplicate_invoice"}) or f"No other invoice {inv.invoice_number} from this supplier"},
        {"key": "po", "label": "Linked to a purchase order", "ok": po is not None,
         "detail": exc_detail({"missing_po"}) or (f"{po.po_number}" if po else "No PO linked")},
        {"key": "price", "label": "Price matches the PO", "ok": (None if not checked else "price_mismatch" not in open_types and not any(m.verdict == "price_variance" for m in mlines.values())),
         "detail": exc_detail({"price_mismatch"}) or ("Within tolerance on every line" if checked else "Not checked yet")},
        {"key": "quantity", "label": "Billed quantity received and accepted",
         "ok": (None if not checked else not ({"qty_mismatch", "missing_grn", "failed_quality"} & open_types) and hold_sub == 0),
         "detail": exc_detail({"qty_mismatch", "missing_grn", "failed_quality"}) or ("Everything billed was accepted" if checked else "Not checked yet")},
        {"key": "terms", "label": "Terms match the PO", "ok": "contract_deviation" not in open_types,
         "detail": exc_detail({"contract_deviation"}) or (f"{inv.payment_terms or 'Terms'} · due {inv.due_date}" if inv.due_date else (inv.payment_terms or "No terms printed"))},
    ]

    # --- Recommendation ------------------------------------------------------------------------------
    blocking = [e for e in open_excs if e.type not in MATCH_EXCEPTION_TYPES and e.type != "extraction_uncertainty"]
    cur = inv.currency
    actions: list[str] = []
    if inv.status == "paid":
        kind, headline, reason = "paid", f"Paid {_money(cur, inv.total)}", "This invoice has been paid."
    elif inv.status == "rejected":
        kind, headline, reason = "rejected", "Rejected", "This invoice was rejected and will not be paid."
    elif inv.status in ("approved", "partially_paid"):
        from app.services.payments import payable_amount
        kind, headline = "approved", f"Approved · {_money(cur, payable_amount(db, inv))} to pay"
        reason = f"Scheduled for the payment run on or before {inv.due_date}." if inv.due_date else "Ready to record payment."
    elif uncertain:
        kind = "confirm_fields"
        headline = f"Confirm {len(uncertain)} value{'s' if len(uncertain) != 1 else ''} before deciding"
        reason = "TechBit isn't sure it read these correctly. Check each against the document, then it will finish the checks."
    elif not checked and not blocking:
        kind, headline = "not_checked", "Run the checks"
        reason = "This invoice hasn't been compared with its purchase order and goods receipt yet."
        actions = ["process"]
    elif blocking:
        kind, headline = "hold", f"Hold · {_money(cur, inv.total)} not payable yet"
        reason = "; ".join(sorted({e.reason for e in blocking}))[:400]
        actions = ["open_exceptions"]
    elif hold_sub > 0:
        kind = "pay_part"
        headline = f"Pay {_money(cur, pay_total)} · hold {_money(cur, hold_total)}"
        notes = [ln["note"] for ln in lines_out if ln["payable"] and _d(ln["payable"]["hold"]) > 0 and ln["note"]]
        reason = (notes[0] + ". " if notes else "") + "Everything else checks out."
        actions = ["approve_partial", "hold_all"]
    else:
        kind = "pay_full"
        headline = f"Pay {_money(cur, inv.total)} in full"
        extra = ""
        if po is not None and inv.subtotal is not None and _d(inv.tax) > 0 and abs(_d(po.total_amount) - sub) <= CENT:
            extra = f" The {_money(cur, inv.tax)} above the PO is tax, which the PO excludes."
        reason = "Everything billed was ordered, delivered and accepted, at the PO price." + extra
        actions = ["approve_full"]

    limit = APPROVAL_LIMITS.get(role or "", ZERO)
    approve_amount = pay_total if kind == "pay_part" else _d(inv.total)
    trail = [
        {"at": a.at.isoformat() if a.at else None, "action": a.action, "actor": a.actor_type, "reason": a.reason}
        for a in db.query(AuditLog).filter(AuditLog.entity_id == str(inv.id)).order_by(AuditLog.id.desc()).limit(8).all()
    ]
    return {
        "invoice": {
            "id": str(inv.id), "number": inv.invoice_number, "status": inv.status, "currency": cur,
            "supplier": sup.display_name if sup else None, "po_number": po.po_number if po else None,
            "invoice_date": str(inv.invoice_date) if inv.invoice_date else None,
            "due_date": str(inv.due_date) if inv.due_date else None, "payment_terms": inv.payment_terms,
            "document_id": str(inv.document_id) if inv.document_id else None,
        },
        "recommendation": {
            "kind": kind, "headline": headline, "reason": reason, "actions": actions,
            "pay_amount": _s(pay_total if kind == "pay_part" else (_d(inv.total) if kind == "pay_full" else ZERO)),
            "hold_amount": _s(hold_total if kind == "pay_part" else ZERO),
        },
        "lines": lines_out,
        "totals": {
            "invoice": {"subtotal": _s(_d(inv.subtotal)) if inv.subtotal is not None else None, "tax": _s(_d(inv.tax)), "total": _s(_d(inv.total))},
            "po": {"subtotal": _s(po_sub) if po_sub else (_s(_d(po.total_amount)) if po else None), "tax_note": "PO excludes tax" if po else None},
            "received": {"subtotal": _s(received_sub) if checked else None, "tax": _s(_c(received_sub * ratio)) if checked else None,
                         "total": _s(_c(received_sub * (1 + ratio))) if checked else None},
            "payable": {"subtotal": _s(payable_sub) if checked else None, "tax": _s(_c(pay_total - payable_sub)) if checked else None,
                        "total": _s(pay_total) if checked else None},
        },
        "checks": checks,
        "checks_passed": sum(1 for c in checks if c["ok"]),
        "uncertain_fields": uncertain,
        "open_exceptions": [{"id": str(e.id), "type": e.type, "reason": e.reason, "amount_at_risk": _s(_d(e.amount_at_risk))} for e in open_excs],
        "payment": {
            "pay_to": f"Account ending {sup.bank_last4}" if sup and sup.bank_last4 else None,
            "due_date": str(inv.due_date) if inv.due_date else None,
            "role": role, "limit": _s(limit) if limit < Decimal("999999999") else None,
            "within_limit": approve_amount <= limit,
        },
        "trail": trail,
        "einvoice": _einvoice_summary(db, inv),
    }


class DecisionError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def decide(db: Session, inv: Invoice, actor_id: UUID, role: str, action: str, comment: Optional[str] = None) -> dict[str, Any]:
    """Carry out a decision through the existing workflow and exception actions."""
    from app.services.exceptions import perform_exception_action
    from app.services.invoice_workflow import WorkflowError, approve_invoice, process_invoice

    try:
        if action == "process":
            process_invoice(db, inv, actor_id)
        elif action == "approve_full":
            approve_invoice(db, inv, actor_id, role)
        elif action in ("approve_partial", "hold_all"):
            match = db.query(MatchResult).filter(MatchResult.invoice_id == inv.id).first()
            targets = [e for e in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv.id).all()
                       if e.status not in TERMINAL and (e.type in MATCH_EXCEPTION_TYPES or action == "hold_all")]
            if not targets:
                raise DecisionError(400, "Nothing to decide: no open exception on this invoice")
            if action == "approve_partial":
                others = [e for e in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv.id).all()
                          if e.status not in TERMINAL and e.type not in MATCH_EXCEPTION_TYPES]
                if others:
                    raise DecisionError(400, "Resolve the other open exceptions first: " + ", ".join(sorted({e.type for e in others})))
                _, hold_total = _hold_totals(inv, _d(match.amount_at_risk) if match else ZERO)
                weights = [_d(e.amount_at_risk) for e in targets]
                wsum = sum(weights, ZERO) or Decimal(len(targets))
                remaining = hold_total
                for i, e in enumerate(targets):
                    share = remaining if i == len(targets) - 1 else _c(hold_total * (weights[i] or 1) / wsum)
                    remaining -= share
                    perform_exception_action(db, e, actor_id, role, "accept_partial",
                                             comment=comment or "Pay the accepted part, hold the rest (Review decision)",
                                             pay_amount=_c(_d(inv.total) - hold_total), hold_amount=share)
            else:
                for e in targets:
                    perform_exception_action(db, e, actor_id, role, "hold_payment", comment=comment or "Hold all (Review decision)")
            db.commit()
        else:
            raise DecisionError(400, f"Unknown decision: {action}")
    except WorkflowError as e:
        raise DecisionError(e.status_code, e.detail)
    except ValueError as e:
        db.rollback()
        raise DecisionError(400, str(e))
    db.refresh(inv)
    return build_decision(db, inv, role)


def _einvoice_summary(db: Session, inv: Invoice) -> dict[str, Any]:
    from app.services.einvoice import summary

    return summary(db, inv)
