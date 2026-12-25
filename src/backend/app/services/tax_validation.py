"""Deterministic invoice arithmetic and tax validation.

Validates:
  - Each line amount == qty * unit_price (within rounding tolerance)
  - Sum of line amounts == subtotal (when subtotal present)
  - Tax amount consistent with tax rate (configurable, Malaysia SST defaults)
  - total == subtotal + tax + freight (within rounding tolerance)

Never uses AI or floats. All money math is Decimal.
"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.invoice import Invoice, InvoiceLine
from app.services.audit import create_audit_entry, get_last_audit_hash

CENT = Decimal("0.01")
# Malaysia tax rules loaded from jurisdiction pack app/tax_packs/my.yaml (data, not hard-coded rates).
from app.services.tax_packs import load_pack as _load_tax_pack
from app.services.invoice_status import INV_EXCEPTION, set_invoice_status  # noqa: F401
_MY_PACK = _load_tax_pack("MY")
ROUND_TOLERANCE = Decimal(str(_MY_PACK.get("tolerances", {}).get("arithmetic", "0.05")))  # Allow up to RM0.05 rounding variance

# Malaysia SST configuration from MY jurisdiction pack (preserves Stage 2 exact values)
DEFAULT_TAX_RATES = [Decimal(str(x)) for x in _MY_PACK.get("implied_valid_rates", ["0", "0.05", "0.06", "0.08", "0.10"])]
SERVICE_TAX_ON_GOODS_RATES = {Decimal(str(x)) for x in _MY_PACK.get("service_tax_on_goods_rates", ["0.06"])}
_MY_PRINTED_ABS = Decimal(str(_MY_PACK.get("tolerances", {}).get("printed_rate_abs", "1.00")))
_MY_PRINTED_REL = Decimal(str(_MY_PACK.get("tolerances", {}).get("printed_rate_rel", "0.01")))


def cents(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def _g(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def parse_tax_rate_value(val: Any) -> Optional[Decimal]:
    """Parse a tax rate input ('6%', '6', 6, '0.06', 0.06) into fractional Decimal (0.06)."""
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    has_pct = "%" in s
    s = s.replace("%", "").strip()
    try:
        d = Decimal(s)
    except Exception:
        return None
    if has_pct or d > Decimal("1"):
        d = d / Decimal("100")
    return d.quantize(Decimal("0.00001"))


def extract_printed_tax_rate(text: str) -> Optional[Decimal]:
    """Extract printed SST/service/sales tax percentage from invoice text -> fractional Decimal."""
    if not text:
        return None
    patterns = [
        r"(?:sst|service\s*tax|sales\s*tax|gst)\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"(\d+(?:\.\d+)?)\s*%\s*(?:sst|service\s*tax|sales\s*tax|gst)\b",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            return parse_tax_rate_value(f"{m.group(1)}%")
    if re.search(r"(?:sst|service\s*tax|sales\s*tax)\s*(?:exempt|0%)\b", text, re.I):
        return Decimal("0")
    # Multilingual jurisdiction-pack tax labels fallback (VAT, TVA, BTW, MwSt, DPH, Moms, PPN, ПДВ, 增值税, 消費税, ภาษี..., Arabic)
    from app.services.tax_text_parse import extract_global_printed_rate
    return extract_global_printed_rate(text)


_SERVICE_UOMS = {
    "service", "services", "svc", "job", "visit", "hour", "hours", "hr", "hrs",
    "month", "months", "labour", "labor", "contract",
}


def is_service_line(description: Any, uom: Any) -> bool:
    """Classify whether a line is a service line (vs physical goods) deterministically."""
    u = str(uom or "").strip().lower()
    if u in _SERVICE_UOMS:
        return True
    d = str(description or "").strip().lower()
    if not d:
        return False
    # 'service kit/part/manual' refer to physical parts, not services
    if re.search(r"\bservice\s+(kit|kits|part|parts|manual|interval)\b", d):
        return False
    if re.search(r"\b(services?|labou?r|consulting|consultancy)\b", d):
        return True
    return False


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
    invoice: Any,
    lines: list,
    allowed_tax_rates: Optional[list[Decimal]] = None,
    printed_tax_rate: Any = None,
    doc_text: Optional[str] = None,
) -> dict[str, Any]:
    """Validate arithmetic and tax of an invoice. Pure function (no DB writes)."""
    rates = allowed_tax_rates or DEFAULT_TAX_RATES
    issues: list[dict[str, Any]] = []
    line_issues: list[str] = []

    # 1. Per-line math
    line_sum = Decimal("0")
    for idx, ln in enumerate(lines, start=1):
        qty = Decimal(str(_g(ln, "qty") or 0))
        price = Decimal(str(_g(ln, "unit_price") or 0))
        amt = Decimal(str(_g(ln, "amount") or 0))
        line_sum += amt
        chk = validate_line_arithmetic(qty, price, amt)
        if not chk["passes"]:
            line_issues.append(f"Line {_g(ln, 'line_no', idx)}: {chk['message']}")

    line_sum = cents(line_sum)

    if line_issues:
        issues.append({
            "type": "line_arithmetic_mismatch",
            "detail": "; ".join(line_issues),
            "line_sum": line_sum,
        })

    # 2. Subtotal check (if subtotal provided)
    inv_sub_raw = _g(invoice, "subtotal")
    subtotal = Decimal(str(inv_sub_raw)) if inv_sub_raw is not None else None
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
    tax = Decimal(str(_g(invoice, "tax") or 0))
    inv_total_raw = _g(invoice, "total")
    is_credit_note = (inv_total_raw is not None and Decimal(str(inv_total_raw)) < Decimal("0"))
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

    # 3b. Printed SST rate vs tax amount consistency (Stage 2 follow-up #1)
    p_rate = parse_tax_rate_value(printed_tax_rate)
    if p_rate is None:
        inv_rate_attr = _g(invoice, "tax_rate")
        p_rate = parse_tax_rate_value(inv_rate_attr) if inv_rate_attr is not None else None
    if p_rate is None and doc_text:
        p_rate = extract_printed_tax_rate(doc_text)

    if p_rate is not None and subtotal is not None and subtotal > Decimal("0") and not is_credit_note:
        expected_for_printed = cents(subtotal * p_rate)
        tol = max(_MY_PRINTED_ABS, cents(expected_for_printed * _MY_PRINTED_REL))
        if abs(tax - expected_for_printed) > tol:
            rate_pct = (p_rate * Decimal("100")).quantize(Decimal("0.01"))
            issues.append({
                "type": "incorrect_tax",
                "subtype": "printed_rate_amount_disagreement",
                "detail": (
                    f"Printed SST/tax rate ({rate_pct}%) and tax amount disagree: tax is RM {tax}, "
                    f"but {rate_pct}% on subtotal RM {subtotal} expects RM {expected_for_printed}"
                ),
                "tax_amount": tax,
                "expected_tax": expected_for_printed,
            })

    # 3c. Service-tax-only rates on goods lines -> incorrect_tax (MY pack service_tax_on_goods_rates = 6%)
    if p_rate is not None and p_rate in SERVICE_TAX_ON_GOODS_RATES and lines:
        svc_flags = [is_service_line(_g(ln, "description"), _g(ln, "uom")) for ln in lines]
        goods_lines = [ln for ln, is_svc in zip(lines, svc_flags) if not is_svc]
        explicit_service_label = bool(doc_text and re.search(r"\bservice\s*tax\b", doc_text, re.I))
        if goods_lines and (not any(svc_flags) or explicit_service_label):
            goods_desc = ", ".join(str(_g(ln, "description") or "")[:40] for ln in goods_lines[:4])
            issues.append({
                "type": "incorrect_tax",
                "subtype": "service_tax_on_goods",
                "detail": (
                    f"6% service tax applied to goods lines ({goods_desc}) — 6% is service tax rate; "
                    "physical goods are taxed under sales tax (5%/10%), not 6% service tax"
                ),
                "tax_amount": tax,
            })

    # 4. Total check: total = subtotal + tax + freight
    total = Decimal(str(inv_total_raw or 0))
    freight = Decimal(str(_g(invoice, "freight") or 0))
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
        "printed_tax_rate": str(p_rate) if p_rate is not None else None,
    }


def run_tax_validation(
    db: Session,
    invoice: Invoice,
    actor_id: Optional[UUID] = None,
    allowed_tax_rates: Optional[list[Decimal]] = None,
    create_exceptions: bool = True,
    printed_tax_rate: Any = None,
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

    result = validate_invoice_tax_and_math(invoice, lines, allowed_tax_rates, printed_tax_rate=printed_tax_rate)

    if not result["valid"] and create_exceptions:
        # Group by mapped exception type so an invoice gets at most one incorrect_tax and one qty_mismatch row
        grouped: dict[str, list[dict]] = {}
        for issue in result["issues"]:
            mapped = "incorrect_tax" if "tax" in issue["type"] else "qty_mismatch"
            grouped.setdefault(mapped, []).append(issue)
        for mapped_type, grp in grouped.items():
            impact = Decimal("0")
            for issue in grp:
                if "delta" in issue:
                    impact += abs(issue["delta"])
                elif "tax_amount" in issue:
                    impact += issue["tax_amount"]
            details = "; ".join(i["detail"] for i in grp)

            from app.services.exception_helpers import upsert_open_exception
            exc = upsert_open_exception(
                db, invoice.org_id, invoice.id, mapped_type,
                f"Tax/arithmetic validation failed ({details})",
                amount_at_risk=impact,
                assigned_role="manager",
                recommended_resolution="Verify tax rate and recalculate invoice total with supplier",
            )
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
            set_invoice_status(invoice, INV_EXCEPTION)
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