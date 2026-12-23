"""Deterministic invoice arithmetic and tax validation.

Validates:
  - Each line amount == qty * unit_price (within rounding tolerance)
  - Sum of line amounts == subtotal (when subtotal present)
  - Tax amount consistent with tax rate (configurable, Malaysia SST defaults)
  - total == subtotal + tax + freight (within rounding tolerance)

Never uses AI or floats. All money math is Decimal.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.invoice import Invoice, InvoiceLine
from app.services.audit import create_audit_entry, get_last_audit_hash

CENT = Decimal("0.01")
ROUND_TOLERANCE = Decimal("0.05")  # Allow up to RM0.05 rounding variance

# Malaysia SST configuration (configurable — NOT claimed as legal compliance certification)
# Reference rates: Service tax 6%/8% (configurable), Sales tax 5%/10%, 0% exempt
DEFAULT_TAX_RATES = [Decimal("0"), Decimal("0.05"), Decimal("0.06"), Decimal("0.08"), Decimal("0.10")]


def cents(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def validate_line_arithmetic(qty: Decimal, unit_price: Decimal, amount: Decimal) -> dict[str, Any]:
    """Check qty * unit_price == amount."""
    expected = cents(qty * unit_price)
    delta = amount - expected
    passes = abs(delta) <= ROUND_TOLERANCE
    return {
        "passes": passes,
        "expected": expected,
        "actual": amount,
        "delta": delta,
        "message": None if passes else f"Line amount {amount} != qty {qty} × price {unit_price} (expected {expected}, delta {delta})",
    }


def validate_invoice_tax_and_math(
    invoice: Invoice,
    lines: list[InvoiceLine],
    allowed_tax_rates: Optional[list[Decimal]] = None,
) -> dict[str, Any]:
    """Validate arithmetic and tax of an invoice. Pure function (no DB writes)."""
    rates = allowed_tax_rates or DEFAULT_TAX_RATES
    issues: list[dict[str, Any]] = []
    line_issues: list[str] = []

    # 1. Per-line math
    line_sum = Decimal("0")
    for ln in lines:
        qty = Decimal(str(ln.qty or 0))
        price = Decimal(str(ln.unit_price or 0))
        amt = Decimal(str(ln.amount or 0))
        line_sum += amt
        chk = validate_line_arithmetic(qty, price, amt)
        if not chk["passes"]:
            line_issues.append(f"Line {ln.line_no}: {chk['message']}")

    line_sum = cents(line_sum)

    if line_issues:
        issues.append({
            "type": "line_arithmetic_mismatch",
            "detail": "; ".join(line_issues),
            "line_sum": line_sum,
        })

    # 2. Subtotal check (if subtotal provided)
    subtotal = Decimal(str(invoice.subtotal)) if invoice.subtotal is not None else None
    effective_subtotal = subtotal if subtotal is not None else line_sum

    if subtotal is not None and abs(subtotal - line_sum) > ROUND_TOLERANCE:
        issues.append({
            "type": "subtotal_mismatch",
            "detail": f"Subtotal {subtotal} != sum of lines {line_sum}",
            "expected": line_sum,
            "actual": subtotal,
            "delta": subtotal - line_sum,
        })

    # 3. Tax check
    tax = Decimal(str(invoice.tax or 0))
    is_credit_note = (invoice.total is not None and Decimal(str(invoice.total)) < Decimal("0"))
    if tax < Decimal("0") and not is_credit_note:
        issues.append({"type": "negative_tax", "detail": f"Tax is negative: {tax}", "actual": tax})

    # Determine implied tax rate if effective_subtotal > 0
    implied_rate: Optional[Decimal] = None
    rate_matches = False
    if effective_subtotal > Decimal("0"):
        implied_rate = tax / effective_subtotal
        # Allow small tolerance on rate (e.g., 0.001 = 0.1%)
        rate_tolerance = Decimal("0.002")
        for r in rates:
            expected_tax = cents(effective_subtotal * r)
            if abs(tax - expected_tax) <= max(ROUND_TOLERANCE, cents(expected_tax * Decimal("0.02"))):
                rate_matches = True
                break
        if not rate_matches and tax > Decimal("0"):
            issues.append({
                "type": "incorrect_tax",
                "detail": f"Tax {tax} on subtotal {effective_subtotal} implies {implied_rate * 100:.2f}% rate — not matching allowed rates {[str(r*100) + '%' for r in rates]}",
                "tax_amount": tax,
                "effective_subtotal": effective_subtotal,
                "implied_rate": str(implied_rate),
                "allowed_rates": [str(r) for r in rates],
            })

    # 4. Total check: total = subtotal + tax + freight
    total = Decimal(str(invoice.total or 0))
    freight = Decimal(str(invoice.freight or 0))
    expected_total = cents(effective_subtotal + tax + freight)
    total_delta = total - expected_total

    if abs(total_delta) > ROUND_TOLERANCE:
        issues.append({
            "type": "total_mismatch",
            "detail": f"Total {total} != subtotal {effective_subtotal} + tax {tax} + freight {freight} = {expected_total}",
            "expected": expected_total,
            "actual": total,
            "delta": total_delta,
        })

    return {
        "valid": len(issues) == 0,
        "issues": issues,
        "line_sum": line_sum,
        "effective_subtotal": effective_subtotal,
        "tax": tax,
        "freight": freight,
        "total": total,
        "expected_total": expected_total,
        "implied_tax_rate": str(implied_rate) if implied_rate is not None else None,
    }


def run_tax_validation(
    db: Session,
    invoice: Invoice,
    actor_id: Optional[UUID] = None,
    allowed_tax_rates: Optional[list[Decimal]] = None,
    create_exceptions: bool = True,
) -> dict[str, Any]:
    """Run validation, persist audit record, and generate exceptions if invalid."""
    from datetime import datetime, timedelta
    from app.models.exceptions import Approval, ExceptionRecord

    lines = (
        db.query(InvoiceLine)
        .filter(InvoiceLine.invoice_id == invoice.id)
        .order_by(InvoiceLine.line_no)
        .all()
    )

    result = validate_invoice_tax_and_math(invoice, lines, allowed_tax_rates)

    if not result["valid"] and create_exceptions:
        for issue in result["issues"]:
            # Calculate financial impact for this issue
            impact = Decimal("0")
            if "delta" in issue:
                impact = abs(issue["delta"])
            elif "tax_amount" in issue:
                impact = issue["tax_amount"]

            exc = ExceptionRecord(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                type="incorrect_tax" if "tax" in issue["type"] else "qty_mismatch",
                status="open",
                amount_at_risk=float(impact),
                reason=f"Tax/arithmetic validation failed ({issue['type']}): {issue['detail']}",
                recommended_resolution="Verify tax rate and recalculate invoice total with supplier",
                assigned_role="manager",
                sla_due_at=datetime.now(timezone.utc) + timedelta(hours=48),
            )
            db.add(exc)
            db.flush()

            # Hold payment on tax/arithmetic exception
            approval = Approval(
                org_id=invoice.org_id,
                exception_id=exc.id,
                actor_id=actor_id or UUID(int=0),
                action="hold_payment",
                hold_amount=float(impact),
                comment=f"Auto-generated from tax/arithmetic validation: {issue['type']}",
                decided_at=datetime.now(timezone.utc),
            )
            db.add(approval)

        # Mark invoice as exception status if it was clean
        if invoice.status not in ("paid", "rejected"):
            invoice.status = "exception"
            invoice.gate_passed = False

        db.flush()

    # Audit
    prev_hash = get_last_audit_hash(db, invoice.org_id)
    create_audit_entry(
        db=db,
        org_id=invoice.org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="invoice.tax_validated",
        entity_type="invoice",
        entity_id=str(invoice.id),
        before=None,
        after={
            "valid": result["valid"],
            "issue_count": len(result["issues"]),
            "issues": [i["type"] for i in result["issues"]],
            "implied_tax_rate": result["implied_tax_rate"],
        },
        reason="Invoice arithmetic and tax validation executed",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    return result


from datetime import timezone