"""Deterministic invoice matching engine (Phase 3A).

Matches invoices against POs, GRNs, quality inspections, and tolerance policies.
All monetary and quantity calculations use Decimal exclusively.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.models.exceptions import Approval, ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Invoice, InvoiceLine
from app.models.matching import MatchLineResult, MatchResult
from app.models.payment import TolerancePolicy, UOMConversion
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.services.audit import create_audit_entry, get_last_audit_hash

# Match verdicts
MATCH_CLEAN = "clean"
MATCH_PRICE_VARIANCE = "price_variance"
MATCH_QTY_MISMATCH = "qty_mismatch"
MATCH_NO_PO = "no_po"
MATCH_UNMATCHED_LINE = "unmatched_line"
MATCH_MIXED = "mixed"

# Line verdicts
LINE_MATCHED = "matched"
LINE_PRICE_VARIANCE = "price_variance"
LINE_QTY_OVER_RECEIPT = "qty_over_receipt"
LINE_QTY_OVER_ORDER = "qty_over_order"
LINE_UNMATCHED = "unmatched_line"
LINE_FAVORABLE = "favorable"

# Exception types
EXC_PRICE_MISMATCH = "price_mismatch"
EXC_QTY_MISMATCH = "qty_mismatch"
EXC_DUPLICATE_INVOICE = "duplicate_invoice"
EXC_MISSING_PO = "missing_po"
EXC_MISSING_GRN = "missing_grn"
EXC_FAILED_QUALITY = "failed_quality"
EXC_UNKNOWN_SUPPLIER = "unknown_supplier"
EXC_INCORRECT_TAX = "incorrect_tax"
EXC_BANK_DETAIL_CHANGE = "bank_detail_change"
EXC_EXTRACTION_UNCERTAINTY = "extraction_uncertainty"
EXC_OVERDUE_INVOICE = "overdue_invoice"
EXC_CONTRACT_DEVIATION = "contract_deviation"
EXC_SUPPLIER_MISMATCH = "supplier_mismatch"

# Decision actions
ACTION_SHORT_PAY = "short_pay"
ACTION_LINK_PO = "link_po"
ACTION_APPROVE_WITHOUT_PO = "approve_without_po"
ACTION_APPROVE_AS_IS = "approve_as_is"
ACTION_REJECT = "reject"
ACTION_HOLD_PAYMENT = "hold_payment"
ACTION_ACCEPT_PARTIAL = "accept_partial"
ACTION_ESCALATE = "escalate"
ACTION_REASSIGN = "reassign"
ACTION_REQUEST_CLARIFICATION = "request_clarification"

ZERO = Decimal("0")
CENT = Decimal("0.01")


def cents(value: Decimal) -> Decimal:
    """Round to cents, half up."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def get_tolerance_policy(db: Session, org_id: UUID) -> tuple[Decimal, Decimal]:
    """Get the active tolerance policy for an organization."""
    policy = (
        db.query(TolerancePolicy)
        .filter(TolerancePolicy.org_id == org_id)
        .order_by(TolerancePolicy.created_at.desc())
        .first()
    )
    if policy:
        return Decimal(str(policy.pct)), Decimal(str(policy.abs_amount))
    # Default: 2% or RM25, whichever is lower
    return Decimal("0.02"), Decimal("25.00")


def convert_uom(
    db: Session,
    org_id: UUID,
    from_uom: str,
    to_uom: str,
    quantity: Decimal,
    effective_date: Optional[date] = None,
) -> Optional[Decimal]:
    """Convert quantity between UOMs. Returns None if no conversion rule exists."""
    if from_uom == to_uom:
        return quantity

    from app.services.uom import convert_quantity

    try:
        return convert_quantity(
            db=db,
            org_id=org_id,
            from_uom=from_uom,
            to_uom=to_uom,
            quantity=float(quantity),
            effective_date=effective_date,
        )
    except ValueError:
        return None


def normalize_invoice_number(number: Optional[str]) -> str:
    """Normalize invoice number for duplicate detection."""
    if not number:
        return ""
    import re

    s = re.sub(r"[^A-Z0-9]", "", number.upper())
    s = re.sub(r"^(INVOICE|INV)(?=\d)", "", s)
    if s.isdigit():
        s = s.lstrip("0") or "0"
    return s


def compute_line_tolerance(
    expected_unit: Decimal,
    qty: Decimal,
    amount: Decimal,
    pct: Decimal,
    abs_amount: Decimal,
) -> dict[str, Any]:
    """Compute tolerance check for a line item."""
    expected_ext = cents(expected_unit * qty)
    delta = amount - expected_ext
    pct_allowed = pct * expected_ext
    allowed_exact = min(pct_allowed, abs_amount)
    favorable = delta < 0
    passes = favorable or abs(delta) <= allowed_exact
    delta_pct = (delta / expected_ext * 100).quantize(Decimal("0.00001")) if expected_ext != 0 else None
    exceeds_pct = abs(delta) > pct_allowed
    exceeds_abs = abs(delta) > abs_amount

    return {
        "expected_unit": expected_unit,
        "qty": qty,
        "amount": amount,
        "expected_ext": expected_ext,
        "delta": delta,
        "allowed": cents(allowed_exact),
        "delta_pct": delta_pct,
        "passes": passes,
        "favorable": favorable,
        "exceeds_pct": exceeds_pct,
        "exceeds_abs": exceeds_abs,
        "pct_limit": pct,
        "abs_limit": abs_amount,
    }


def get_cumulative_invoiced_qty(
    db: Session, po_line_id: UUID, exclude_invoice_id: Optional[UUID] = None
) -> Decimal:
    """Get cumulative invoiced quantity for a PO line across all invoices."""
    query = select(func.sum(InvoiceLine.qty)).where(
        InvoiceLine.po_line_id == po_line_id,
        InvoiceLine.qty.is_not(None),
    )
    if exclude_invoice_id is not None:
        query = query.where(InvoiceLine.invoice_id != exclude_invoice_id)

    result = db.execute(query).scalar()
    return Decimal(str(result or 0))


def get_cumulative_accepted_qty(
    db: Session, po_line_id: UUID, exclude_grn_id: Optional[UUID] = None
) -> Decimal:
    """Get cumulative accepted quantity for a PO line across all GRNs/inspections."""
    from sqlalchemy import and_

    query = select(func.sum(QualityInspection.qty_accepted)).join(
        GoodsReceiptLine, QualityInspection.grn_line_id == GoodsReceiptLine.id
    ).where(
        GoodsReceiptLine.po_line_id == po_line_id,
        QualityInspection.qty_accepted.is_not(None),
    )
    if exclude_grn_id is not None:
        query = query.where(GoodsReceiptLine.grn_id != exclude_grn_id)

    result = db.execute(query).scalar()
    return Decimal(str(result or 0))


def get_cumulative_received_qty(db: Session, po_line_id: UUID) -> Decimal:
    """Get cumulative received quantity for a PO line across all GRNs."""
    result = db.execute(
        select(func.sum(GoodsReceiptLine.qty_received)).where(
            GoodsReceiptLine.po_line_id == po_line_id,
            GoodsReceiptLine.qty_received.is_not(None),
        )
    ).scalar()
    return Decimal(str(result or 0))


def get_available_accepted_qty(
    db: Session,
    po_line_id: UUID,
    exclude_invoice_id: Optional[UUID] = None,
) -> Decimal:
    """Get accepted quantity not yet invoiced by other invoices."""
    accepted = get_cumulative_accepted_qty(db, po_line_id)
    already_invoiced = get_cumulative_invoiced_qty(db, po_line_id, exclude_invoice_id)
    return max(accepted - already_invoiced, ZERO)


def match_invoice(
    db: Session,
    invoice: Invoice,
    actor_id: Optional[UUID] = None,
) -> MatchResult:
    """Run deterministic matching for an invoice against PO, GRN, and quality records.

    Returns a MatchResult with per-line verdicts and hold amounts.
    """
    org_id = invoice.org_id
    pct, abs_amount = get_tolerance_policy(db, org_id)

    # Get invoice lines
    invoice_lines = (
        db.query(InvoiceLine)
        .filter(InvoiceLine.invoice_id == invoice.id)
        .order_by(InvoiceLine.line_no)
        .all()
    )

    # Create or reuse MatchResult (invoice_id is UNIQUE — re-matching updates in place)
    existing_mr = db.query(MatchResult).filter(MatchResult.invoice_id == invoice.id).first()
    if existing_mr is not None:
        db.query(MatchLineResult).filter(MatchLineResult.match_result_id == existing_mr.id).delete(synchronize_session=False)
        match_result = existing_mr
        match_result.verdict = MATCH_UNMATCHED_LINE
        match_result.tolerance_pct = pct
        match_result.tolerance_abs = abs_amount
        match_result.expected_total = Decimal(str(invoice.total or 0))
        match_result.total_delta = Decimal(str(invoice.total or 0))
        match_result.amount_at_risk = Decimal(str(invoice.total or 0))
        match_result.lines_verified = 0
        match_result.lines_total = len(invoice_lines)
        match_result.computed_at = datetime.now(timezone.utc)
    else:
        match_result = MatchResult(
            invoice_id=invoice.id,
            verdict=MATCH_UNMATCHED_LINE,
            tolerance_pct=pct,
            tolerance_abs=abs_amount,
            expected_total=Decimal(str(invoice.total or 0)),
            total_delta=Decimal(str(invoice.total or 0)),
            amount_at_risk=Decimal(str(invoice.total or 0)),
            lines_verified=0,
            lines_total=len(invoice_lines),
            computed_at=datetime.now(timezone.utc),
        )
        db.add(match_result)
    db.flush()

    # No lines to match
    if not invoice_lines:
        match_result.verdict = MATCH_UNMATCHED_LINE
        _audit_match(db, invoice, match_result, actor_id)
        db.commit()
        return _apply_tax_validation(db, invoice, match_result, actor_id)

    # No PO linked
    if not invoice.po_id:
        line_results = []
        total_at_risk = ZERO
        expected_total = ZERO

        for line in invoice_lines:
            line_amount = Decimal(str(line.amount or 0))
            line_result = MatchLineResult(
                match_result_id=match_result.id,
                invoice_line_id=line.id,
                po_line_id=None,
                grn_qty=None,
                accepted_qty=None,
                expected_unit_price=None,
                expected_source=None,
                expected_amount=None,
                delta_amount=line_amount,
                delta_pct=None,
                allowed_amount=None,
                verdict=LINE_UNMATCHED,
                hold_amount=line_amount,
                note="No purchase order linked",
            )
            db.add(line_result)
            line_results.append(line_result)
            total_at_risk += line_amount
            expected_total += line_amount

        match_result.verdict = MATCH_NO_PO
        match_result.amount_at_risk = total_at_risk
        match_result.expected_total = expected_total
        match_result.lines_verified = 0
        match_result.lines_total = len(line_results)
        db.flush()
        _audit_match(db, invoice, match_result, actor_id)
        db.commit()
        return _apply_tax_validation(db, invoice, match_result, actor_id)

    # Has PO - match against PO lines
    po = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.id == invoice.po_id, PurchaseOrder.org_id == org_id)
        .first()
    )
    if not po:
        line_results = []
        total_at_risk = ZERO

        for line in invoice_lines:
            line_amount = Decimal(str(line.amount or 0))
            line_result = MatchLineResult(
                match_result_id=match_result.id,
                invoice_line_id=line.id,
                po_line_id=None,
                grn_qty=None,
                accepted_qty=None,
                expected_unit_price=None,
                expected_source=None,
                expected_amount=None,
                delta_amount=line_amount,
                delta_pct=None,
                allowed_amount=None,
                verdict=LINE_UNMATCHED,
                hold_amount=line_amount,
                note="PO not found or not in this organization",
            )
            db.add(line_result)
            line_results.append(line_result)
            total_at_risk += line_amount

        match_result.verdict = MATCH_NO_PO
        match_result.amount_at_risk = total_at_risk
        match_result.expected_total = ZERO
        match_result.total_delta = Decimal(str(invoice.total or 0))
        match_result.lines_verified = 0
        match_result.lines_total = len(line_results)
        db.flush()
        _audit_match(db, invoice, match_result, actor_id)
        db.commit()
        return _apply_tax_validation(db, invoice, match_result, actor_id)

    # Build PO line lookup by ID
    po_lines = {str(ln.id): ln for ln in po.lines}

    line_match_results = []
    total_at_risk = ZERO
    total_expected = ZERO
    lines_verified = 0
    failure_types = set()

    for inv_line in invoice_lines:
        inv_qty = Decimal(str(inv_line.qty or 0))
        inv_unit_price = Decimal(str(inv_line.unit_price or 0))
        inv_amount = Decimal(str(inv_line.amount or 0))
        inv_uom = inv_line.uom or ""

        po_line_id = inv_line.po_line_id
        po_line = None
        if po_line_id and str(po_line_id) in po_lines:
            po_line = po_lines[str(po_line_id)]

        if not po_line:
            line_result = _create_line_result(
                match_result_id=match_result.id,
                invoice_line_id=inv_line.id,
                po_line_id=None,
                grn_qty=None,
                accepted_qty=None,
                expected_unit_price=None,
                expected_source=None,
                expected_amount=None,
                delta_amount=inv_amount,
                delta_pct=None,
                allowed_amount=None,
                verdict=LINE_UNMATCHED,
                hold_amount=inv_amount,
                note="Invoice line not linked to a PO line",
            )
            db.add(line_result)
            line_match_results.append(line_result)
            total_at_risk += inv_amount
            failure_types.add("unmatched")
            continue

        # Get PO line details
        po_qty = Decimal(str(po_line.qty_ordered))
        po_unit_price = Decimal(str(po_line.unit_price))
        po_uom = po_line.uom

        # UOM conversion if needed
        if inv_uom and inv_uom != po_uom:
            original_inv_qty = inv_qty
            converted = convert_uom(db, org_id, inv_uom, po_uom, inv_qty)
            if converted is not None and converted != ZERO:
                # Convert unit price to PO UOM: unit_price_po_uom = inv_unit_price * original_qty / converted_qty
                inv_unit_price = (inv_unit_price * original_inv_qty) / converted
                inv_qty = converted
            else:
                line_result = _create_line_result(
                    match_result_id=match_result.id,
                    invoice_line_id=inv_line.id,
                    po_line_id=po_line.id,
                    grn_qty=None,
                    accepted_qty=None,
                    expected_unit_price=po_unit_price,
                    expected_source="po",
                    expected_amount=cents(po_unit_price * inv_qty),
                    delta_amount=inv_amount - cents(po_unit_price * inv_qty),
                    delta_pct=None,
                    allowed_amount=None,
                    verdict=LINE_UNMATCHED,
                    hold_amount=inv_amount,
                    note=f"Cannot convert UOM {inv_uom} to {po_uom}",
                )
                db.add(line_result)
                line_match_results.append(line_result)
                total_at_risk += inv_amount
                failure_types.add("unmatched")
                continue

        # Get cumulative accepted quantity for this PO line (not yet invoiced)
        accepted_available = get_available_accepted_qty(
            db, po_line.id, exclude_invoice_id=invoice.id
        )
        po_received = get_cumulative_received_qty(db, po_line.id)

        # Tolerance check
        tolerance = compute_line_tolerance(
            expected_unit=po_unit_price,
            qty=inv_qty,
            amount=inv_amount,
            pct=pct,
            abs_amount=abs_amount,
        )

        # Quantity check: invoice qty cannot exceed accepted available qty
        qty_over_accepted = inv_qty > accepted_available
        qty_over_order = inv_qty > po_qty

        failures = set()
        if not tolerance["passes"]:
            failures.add("price")
        if qty_over_accepted or qty_over_order:
            failures.add("qty")

        # Calculate hold amount
        payable_qty = inv_qty
        if qty_over_accepted:
            payable_qty = accepted_available
        elif qty_over_order:
            prior_invoiced = get_cumulative_invoiced_qty(db, po_line.id, exclude_invoice_id=invoice.id)
            payable_qty = po_qty - prior_invoiced
            payable_qty = max(payable_qty, ZERO)

        pay_unit = po_unit_price if "price" in failures else inv_unit_price
        hold = max(ZERO, cents(inv_amount - cents(payable_qty * pay_unit)))

        # Determine verdict
        if "price" in failures:
            line_verdict = LINE_PRICE_VARIANCE
        elif qty_over_accepted:
            line_verdict = LINE_QTY_OVER_RECEIPT
        elif qty_over_order:
            line_verdict = LINE_QTY_OVER_ORDER
        elif tolerance["favorable"] and (tolerance["exceeds_pct"] or tolerance["exceeds_abs"]):
            line_verdict = LINE_FAVORABLE
        else:
            line_verdict = LINE_MATCHED

        note_parts = []
        if "price" in failures:
            dp = tolerance["delta_pct"]
            dp_str = f"{dp:.1f}%" if dp is not None else "n/a"
            note_parts.append(f"Price {dp_str} vs tolerance ±{tolerance['pct_limit']*100}%")
        if qty_over_accepted:
            note_parts.append(f"Invoiced {inv_qty} exceeds accepted available {accepted_available}")
        elif qty_over_order:
            note_parts.append(f"Invoiced {inv_qty} exceeds ordered {po_qty}")

        line_result = _create_line_result(
            match_result_id=match_result.id,
            invoice_line_id=inv_line.id,
            po_line_id=po_line.id,
            grn_qty=po_received,
            accepted_qty=accepted_available,
            expected_unit_price=po_unit_price,
            expected_source="po",
            expected_amount=tolerance["expected_ext"],
            delta_amount=tolerance["delta"],
            delta_pct=tolerance["delta_pct"],
            allowed_amount=tolerance["allowed"],
            verdict=line_verdict,
            hold_amount=hold,
            note="; ".join(note_parts) if note_parts else "Within tolerance",
        )
        db.add(line_result)
        line_match_results.append(line_result)

        total_at_risk += hold
        total_expected += cents(inv_amount - hold)
        if line_verdict in (LINE_MATCHED, LINE_FAVORABLE):
            lines_verified += 1
        if failures:
            failure_types.update(failures)

    # Update MatchResult with computed values
    match_result.verdict = _compute_invoice_verdict(failure_types)
    match_result.amount_at_risk = total_at_risk
    match_result.expected_total = total_expected
    match_result.total_delta = Decimal(str(invoice.total or 0)) - total_expected
    match_result.lines_verified = lines_verified
    match_result.lines_total = len(line_match_results)

    db.flush()
    generate_grn_quality_exceptions(db, invoice, actor_id=actor_id)
    _audit_match(db, invoice, match_result, actor_id)
    db.commit()
    return _apply_tax_validation(db, invoice, match_result, actor_id)


def generate_grn_quality_exceptions(
    db: Session,
    invoice: Invoice,
    actor_id: Optional[UUID] = None,
) -> list[ExceptionRecord]:
    """Stage 2 Task 5: raise missing_grn and failed_quality exceptions deterministically.

    - missing_grn: invoice bills a PO line with zero cumulative goods received (no GRN or 0 qty received).
    - failed_quality: PO line has rejected quantity at quality inspection and invoice bills
      beyond available accepted quantity (i.e. bills rejected units). Billing only accepted
      units never triggers failed_quality.
    Idempotent per (invoice, type) via upsert_open_exception.
    """
    from app.services.exception_helpers import upsert_open_exception

    out: list[ExceptionRecord] = []
    inv_lines = (
        db.query(InvoiceLine)
        .filter(InvoiceLine.invoice_id == invoice.id)
        .order_by(InvoiceLine.line_no)
        .all()
    )
    for inv_line in inv_lines:
        if inv_line.po_line_id is None:
            continue
        inv_qty = Decimal(str(inv_line.qty or 0))
        if inv_qty <= ZERO:
            continue
        po_line = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.id == inv_line.po_line_id).first()
        po_number = None
        if po_line is not None:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_line.po_id).first()
            po_number = po.po_number if po else None
        po_label = f"PO {po_number}" if po_number else "PO line"

        # 1. missing_grn — zero goods received
        po_received = get_cumulative_received_qty(db, inv_line.po_line_id)
        if po_received <= ZERO:
            inv_amount = Decimal(str(inv_line.amount or 0))
            uom = inv_line.uom or ""
            exc = upsert_open_exception(
                db, invoice.org_id, invoice.id, EXC_MISSING_GRN,
                f"Invoice line {inv_line.line_no} ({inv_line.description}) bills {inv_qty} {uom} against {po_label} "
                f"with zero goods received (GRN received qty = {po_received}).",
                amount_at_risk=inv_amount,
                assigned_role="manager",
                recommended_resolution="Obtain goods receipt (GRN) confirming physical receipt before payment; do not approve unreceived goods",
            )
            if exc.id not in [x.id for x in out]:
                out.append(exc)

        # 2. failed_quality — rejected quantity at inspection billed by supplier
        rejected_total_raw = db.execute(
            select(func.coalesce(func.sum(QualityInspection.qty_rejected), 0))
            .select_from(QualityInspection)
            .join(GoodsReceiptLine, QualityInspection.grn_line_id == GoodsReceiptLine.id)
            .where(GoodsReceiptLine.po_line_id == inv_line.po_line_id)
        ).scalar()
        rejected_total = Decimal(str(rejected_total_raw or 0))
        if rejected_total > ZERO:
            accepted_available = get_available_accepted_qty(db, inv_line.po_line_id, exclude_invoice_id=invoice.id)
            if inv_qty > accepted_available:
                over_qty = inv_qty - accepted_available
                unit_price = Decimal(str(inv_line.unit_price or 0))
                risk = cents(over_qty * unit_price)
                uom = inv_line.uom or ""
                exc = upsert_open_exception(
                    db, invoice.org_id, invoice.id, EXC_FAILED_QUALITY,
                    f"Invoice line {inv_line.line_no} ({inv_line.description}) bills {inv_qty} {uom} on {po_label} "
                    f"when {rejected_total} {uom} were rejected at quality inspection "
                    f"(only {accepted_available} {uom} accepted/unbilled available; {over_qty} {uom} unsupported by quality).",
                    amount_at_risk=risk,
                    assigned_role="manager",
                    recommended_resolution="Hold payment on rejected items; obtain supplier credit note or corrected invoice",
                )
                if exc.id not in [x.id for x in out]:
                    out.append(exc)

    db.flush()
    return out


def _apply_tax_validation(
    db: Session,
    invoice: Invoice,
    match_result: MatchResult,
    actor_id: Optional[UUID],
) -> MatchResult:
    """Run arithmetic & tax validation on top of matching. Never auto-approves on failure."""
    from app.services.tax_validation import run_tax_validation

    tax_result = run_tax_validation(db, invoice, actor_id=actor_id, create_exceptions=False)
    if not tax_result["valid"]:
        # Sum financial impact of tax/arithmetic issues
        extra = ZERO
        for issue in tax_result["issues"]:
            if "delta" in issue:
                extra += abs(Decimal(str(issue["delta"])))
            elif "tax_amount" in issue:
                extra += Decimal(str(issue["tax_amount"]))
        match_result.amount_at_risk = Decimal(str(match_result.amount_at_risk)) + extra
        if match_result.verdict == MATCH_CLEAN:
            match_result.verdict = "tax_discrepancy"
        invoice.gate_passed = False
        run_tax_validation(db, invoice, actor_id=actor_id, create_exceptions=True)

    db.commit()
    return match_result


def _create_line_result(
    match_result_id: Optional[UUID],
    invoice_line_id: UUID,
    po_line_id: Optional[UUID],
    grn_qty: Optional[Decimal],
    accepted_qty: Optional[Decimal],
    expected_unit_price: Optional[Decimal],
    expected_source: Optional[str],
    expected_amount: Optional[Decimal],
    delta_amount: Optional[Decimal],
    delta_pct: Optional[Decimal],
    allowed_amount: Optional[Decimal],
    verdict: str,
    hold_amount: Decimal,
    note: Optional[str],
) -> MatchLineResult:
    """Create a MatchLineResult instance."""
    return MatchLineResult(
        match_result_id=match_result_id,
        invoice_line_id=invoice_line_id,
        po_line_id=po_line_id,
        grn_qty=float(grn_qty) if grn_qty is not None else None,
        accepted_qty=float(accepted_qty) if accepted_qty is not None else None,
        expected_unit_price=float(expected_unit_price) if expected_unit_price is not None else None,
        expected_source=expected_source,
        expected_amount=float(expected_amount) if expected_amount is not None else None,
        delta_amount=float(delta_amount) if delta_amount is not None else None,
        delta_pct=float(delta_pct) if delta_pct is not None else None,
        allowed_amount=float(allowed_amount) if allowed_amount is not None else None,
        verdict=verdict,
        hold_amount=float(hold_amount),
        note=note,
    )


def _compute_invoice_verdict(failure_types: set[str]) -> str:
    """Compute overall invoice verdict from failure types."""
    if not failure_types:
        return MATCH_CLEAN
    if len(failure_types) == 1:
        if "price" in failure_types:
            return MATCH_PRICE_VARIANCE
        if "qty" in failure_types:
            return MATCH_QTY_MISMATCH
        return MATCH_UNMATCHED_LINE
    return MATCH_MIXED


def _audit_match(
    db: Session,
    invoice: Invoice,
    match_result: MatchResult,
    actor_id: Optional[UUID],
) -> None:
    """Record matching in audit log."""
    prev_hash = get_last_audit_hash(db, invoice.org_id)
    create_audit_entry(
        db=db,
        org_id=invoice.org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="invoice.matched",
        entity_type="invoice",
        entity_id=str(invoice.id),
        before=None,
        after={
            "verdict": match_result.verdict,
            "amount_at_risk": float(match_result.amount_at_risk),
            "expected_total": float(match_result.expected_total),
            "total_delta": float(match_result.total_delta),
            "lines_verified": match_result.lines_verified,
            "lines_total": match_result.lines_total,
        },
        reason=f"Invoice {invoice.invoice_number} matched: {match_result.verdict}",
        prev_hash=prev_hash,
        hash_value="",
    )


def generate_exceptions_from_match(
    db: Session,
    invoice: Invoice,
    match_result: MatchResult,
    actor_id: Optional[UUID] = None,
) -> list[ExceptionRecord]:
    """Generate exception records from match results. Deterministic - no AI."""
    exceptions = []
    org_id = invoice.org_id

    # Get line results
    line_results = (
        db.query(MatchLineResult)
        .filter(MatchLineResult.match_result_id == match_result.id)
        .all()
    )

    # Group by failure type
    price_failures = [lr for lr in line_results if lr.verdict == LINE_PRICE_VARIANCE]
    qty_failures = [lr for lr in line_results if lr.verdict in (LINE_QTY_OVER_RECEIPT, LINE_QTY_OVER_ORDER)]
    unmatched = [lr for lr in line_results if lr.verdict == LINE_UNMATCHED]

    def _get_or_create_open_exc(exc_type: str, hold: Decimal, reason: str, role: str, rec: str, link_action: str):
        """Idempotent per (invoice, type): reuse existing open/escalated exception instead of piling up."""
        existing = (
            db.query(ExceptionRecord)
            .filter(
                ExceptionRecord.invoice_id == invoice.id,
                ExceptionRecord.type == exc_type,
                ExceptionRecord.status.notin_(("resolved", "rejected")),
            )
            .first()
        )
        if existing is not None:
            existing.amount_at_risk = float(hold)
            existing.reason = reason
            exceptions.append(existing)
            return
        exc = ExceptionRecord(
            org_id=org_id,
            invoice_id=invoice.id,
            type=exc_type,
            status="open",
            amount_at_risk=float(hold),
            reason=reason,
            recommended_resolution=rec,
            assigned_role=role,
            sla_due_at=datetime.now(timezone.utc),
        )
        db.add(exc)
        db.flush()
        db.add(Approval(
            org_id=org_id,
            exception_id=exc.id,
            actor_id=actor_id or UUID(int=0),
            action=link_action,
            pay_amount=None,
            hold_amount=float(hold),
            comment=f"Auto-generated from matching: {match_result.verdict}",
            decided_at=datetime.now(timezone.utc),
        ))
        exceptions.append(exc)

    # Price mismatch exception
    if price_failures:
        total_hold = sum(Decimal(str(lr.hold_amount or 0)) for lr in price_failures)
        _get_or_create_open_exc(
            EXC_PRICE_MISMATCH, total_hold,
            f"Price variance on {len(price_failures)} line(s)",
            "manager", "Review unit price against PO/contract", ACTION_HOLD_PAYMENT,
        )

    # Quantity mismatch exception
    if qty_failures:
        total_hold = sum(Decimal(str(lr.hold_amount or 0)) for lr in qty_failures)
        _get_or_create_open_exc(
            EXC_QTY_MISMATCH, total_hold,
            f"Quantity mismatch on {len(qty_failures)} line(s)",
            "manager", "Review against GRN and quality inspection", ACTION_HOLD_PAYMENT,
        )

    # No PO exception
    if match_result.verdict == MATCH_NO_PO:
        _get_or_create_open_exc(
            EXC_MISSING_PO, Decimal(str(match_result.amount_at_risk or 0)),
            "Invoice has no linked purchase order",
            "controller", "Link to existing PO or create retrospective PO", ACTION_LINK_PO,
        )

    # Missing GRN and failed-quality exceptions (idempotent, never duplicated)
    grn_exc = generate_grn_quality_exceptions(db, invoice, actor_id=actor_id)
    existing_ids = {e.id for e in exceptions}
    for e in grn_exc:
        if e.id not in existing_ids:
            exceptions.append(e)

    db.commit()
    return exceptions


def _as_utc_naive(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def check_duplicate_invoice(
    db: Session,
    invoice: Invoice,
    actor_id: Optional[UUID] = None,
) -> dict[str, Any]:
    """Check for duplicate invoices. Returns duplicate assessment.

    Only invoices received EARLIER than `invoice` (non-rejected) can make `invoice` a duplicate;
    rejected invoices are ignored, and the earliest-received original is never a duplicate of a later copy.
    """
    org_id = invoice.org_id
    norm_number = normalize_invoice_number(invoice.invoice_number)

    # Candidate pool excludes this invoice and rejected invoices
    existing = (
        db.query(Invoice)
        .filter(Invoice.org_id == org_id, Invoice.id != invoice.id, Invoice.status != "rejected")
        .all()
    )

    # Strict receipt-order key: created_at UTC + insertion order tie-break (SQLite rowid)
    is_sqlite = db.get_bind().dialect.name == "sqlite"

    def _order_key(inv_obj: Invoice) -> tuple:
        cc = _as_utc_naive(inv_obj.created_at) or datetime.max
        crid = None
        if is_sqlite and inv_obj.id is not None:
            crid = db.execute(select(literal_column("rowid")).select_from(Invoice).where(Invoice.id == inv_obj.id)).scalar()
        ctie_num = crid if crid is not None else (10**18 if is_sqlite else 0)
        ctie_str = "" if is_sqlite else str(inv_obj.id)
        return (cc, ctie_num, ctie_str)

    target_key = _order_key(invoice)
    earlier_with_keys = sorted(
        ((k, cand) for cand in existing if (k := _order_key(cand)) < target_key),
        key=lambda pair: pair[0],
    )
    earlier_candidates = [cand for _, cand in earlier_with_keys]

    best_match = None
    best_score = Decimal("0")

    for old in earlier_candidates:
        old_norm = normalize_invoice_number(old.invoice_number)

        # Hard duplicate: same supplier + same normalized number
        if (
            invoice.supplier_id == old.supplier_id
            and norm_number
            and norm_number == old_norm
        ):
            score = Decimal("1.000")
        else:
            # Soft similarity: similar number + same amount + close date
            num_sim = _trigram_similarity(norm_number, old_norm)
            amount_match = invoice.total is not None and old.total is not None and abs(
                Decimal(str(invoice.total)) - Decimal(str(old.total))
            ) < Decimal("1.00")
            date_close = (
                invoice.invoice_date is not None and old.invoice_date is not None
                and abs((invoice.invoice_date - old.invoice_date).days) <= 7
            )

            if num_sim > Decimal("0.6") and amount_match and date_close:
                score = Decimal("0.80")  # Soft duplicate - human review
            else:
                score = Decimal("0.0")

        if score > best_score:
            best_score = score
            best_match = old

    is_hard_duplicate = best_score >= Decimal("0.90")
    is_soft_duplicate = Decimal("0.75") <= best_score < Decimal("0.90")

    result = {
        "is_duplicate": is_hard_duplicate,
        "is_soft_duplicate": is_soft_duplicate,
        "best_match_id": str(best_match.id) if best_match else None,
        "best_match_number": best_match.invoice_number if best_match else None,
        "similarity_score": float(best_score),
        "hard_block": is_hard_duplicate,
        "human_review": is_soft_duplicate,
    }

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="invoice.duplicate_check",
        entity_type="invoice",
        entity_id=str(invoice.id),
        before=None,
        after=result,
        reason="Duplicate detection check",
        prev_hash=prev_hash,
        hash_value="",
    )

    return result


def _trigram_similarity(a: str, b: str) -> Decimal:
    """Compute trigram similarity between two strings."""
    if not a or not b:
        return Decimal("0")
    ta = set(a[i:i+3] for i in range(len(a) - 2)) if len(a) >= 3 else {a}
    tb = set(b[i:i+3] for i in range(len(b) - 2)) if len(b) >= 3 else {b}
    if not ta and not tb:
        return Decimal("1")
    intersection = len(ta & tb)
    union = len(ta | tb)
    return Decimal(intersection) / Decimal(union) if union > 0 else Decimal("0")
