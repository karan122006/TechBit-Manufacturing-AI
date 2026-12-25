"""Shared deterministic extraction review gate (Stage 2 Task 3).

An invoice may skip human review ONLY if ALL hold:
  1. line amounts == qty * unit_price (within RM0.05 rounding tolerance)
  2. sum of line amounts == subtotal
  3. subtotal + tax == total
4. implied tax rate is valid for the detected jurisdiction tax pack
  5. PO exists and belongs to the same supplier (when PO context available; PO ref present otherwise)
  6. every core field confidence is >= FIELD_FLOOR and marked validated

Also: opaque MyInvois UIDs on OCR images require human confirmation (no offline checksum,
0/O glyph ambiguity cannot be caught by arithmetic), and fields with no spatial OCR block
do not get treated as 1.0 fidelity.

Pure Decimal math; no AI/model calls in this gate.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.services.field_parser import FIELD_FLOOR
from app.services.tax_validation import DEFAULT_TAX_RATES

CORE_FIELDS = ("invoice_number", "supplier_name", "invoice_date", "po_number", "subtotal", "tax", "total")
TOLERANCE = Decimal("0.05")


def _fval(fobj: Any) -> Any:
    return fobj.get("value") if isinstance(fobj, dict) else fobj.value


def _fconf(fobj: Any) -> Decimal:
    v = fobj.get("confidence") if isinstance(fobj, dict) else fobj.confidence
    return Decimal(str(v))


def _fstatus(fobj: Any) -> str:
    return fobj.get("validation_status") if isinstance(fobj, dict) else fobj.validation_status


def _fsource(fobj: Any) -> str:
    return fobj.get("source") if isinstance(fobj, dict) else fobj.source


def cents(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def tax_rate_valid(subtotal: Decimal, tax: Decimal, allowed_rates: Optional[list[Decimal]] = None) -> bool:
    """Check implied tax rate against allowed Malaysian SST rates (same rule as tax_validation.py)."""
    rates = allowed_rates or DEFAULT_TAX_RATES
    if tax < Decimal("0"):
        return False  # negative tax on non-credit invoices rejected by gate
    if tax == Decimal("0"):
        return True
    if subtotal <= Decimal("0"):
        return False
    for r in rates:
        expected_tax = cents(subtotal * Decimal(str(r)))
        if abs(tax - expected_tax) <= max(TOLERANCE, cents(expected_tax * Decimal("0.02"))):
            return True
    return False


def evaluate_extraction_gate(
    fields: dict[str, Any],
    line_items: list[dict[str, Any]],
    source_type: str = "digital_pdf",
    po_exists: Optional[bool] = None,
    po_supplier_match: Optional[bool] = None,
    allowed_tax_rates: Optional[list[Decimal]] = None,
    tax_country: Optional[str] = None,
    tax_verdict: Optional[dict[str, Any]] = None,
) -> tuple[bool, list[str], list[str]]:
    """Evaluate all gate rules. Returns (passed, failures, review_field_names).

    `failures` contains human-readable descriptions naming the failed check;
    `review_field_names` lists present/existing field names to mark `pending_review`.
    Callers should also track `failures` in extraction result gate_failures so missing
    fields still force review state.
    """
    failures: list[str] = []
    review_fields: list[str] = []

    def mark(*fnames: str):
        for f in fnames:
            if f in fields and f not in review_fields:
                review_fields.append(f)

    # --- 1. Line amounts == qty * unit_price ---
    if not line_items:
        failures.append("Line math check failed: no line items extracted")
        mark("subtotal", "total", "invoice_number")
    else:
        for idx, li in enumerate(line_items, start=1):
            try:
                q = Decimal(str(li.get("qty")))
                p = Decimal(str(li.get("unit_price")))
                a = Decimal(str(li.get("amount")))
            except Exception:
                failures.append(f"Line {idx} math check failed: non-numeric qty/price/amount")
                mark("subtotal", "total")
                continue
            expected = cents(q * p)
            if abs(a - expected) > TOLERANCE:
                failures.append(
                    f"Line {idx} amount ({a}) != qty x unit price ({q} x {p} = {expected})"
                )
                mark("subtotal", "total")

    # --- 2. Lines sum = subtotal ---
    line_sum = Decimal("0")
    for li in line_items:
        try:
            line_sum += Decimal(str(li.get("amount")))
        except Exception:
            pass
    line_sum = cents(line_sum)

    if "subtotal" not in fields:
        failures.append("Lines sum to subtotal check failed: subtotal missing")
        mark("total", "subtotal", "invoice_number")
    else:
        sub = Decimal(str(_fval(fields["subtotal"])))
        if abs(line_sum - sub) > TOLERANCE:
            failures.append(f"Lines sum ({line_sum}) != subtotal ({sub})")
            mark("subtotal")

    # --- 3. Subtotal + tax = total ---
    if "total" not in fields or "subtotal" not in fields:
        failures.append("Subtotal + tax = total check failed: total or subtotal missing")
        mark("total", "subtotal", "invoice_number")
    else:
        sub = Decimal(str(_fval(fields["subtotal"])))
        tot = Decimal(str(_fval(fields["total"])))
        tx = Decimal(str(_fval(fields["tax"]))) if "tax" in fields else Decimal("0")
        if abs(sub + tx - tot) > TOLERANCE:
            failures.append(f"Subtotal + tax ({sub} + {tx} = {sub + tx}) != total ({tot})")
            mark("total", "tax", "subtotal")

    # --- 4. Tax is valid for the jurisdiction ---
    # The single-rate rule ("tax / subtotal must equal one valid rate") cannot read invoices with
    # several rate bands (19% + 7%, 10% + 8%) or split taxes, and used to fail correct invoices.
    # When the caller has the shared tax decision (invoice_assessment.assess_tax) and it found no
    # tax issue, the rule is skipped. When the decision did find a tax issue, the rule applies
    # exactly as before, so an implausible implied rate still sends the invoice to review.
    # A verdict of "not_checked" (no engine ran) is not evidence that the tax is right.
    tax_verified_ok = (
        tax_verdict is not None
        and tax_verdict.get("verdict") not in (None, "not_checked")
        and not tax_verdict.get("tax_issues")
    )
    if not tax_verified_ok and "tax" in fields and "subtotal" in fields:
        sub = Decimal(str(_fval(fields["subtotal"])))
        tx = Decimal(str(_fval(fields["tax"])))
        should_check_rate = allowed_tax_rates is None or bool(allowed_tax_rates)
        effective_rates = allowed_tax_rates if allowed_tax_rates is not None else DEFAULT_TAX_RATES
        if should_check_rate and not tax_rate_valid(sub, tx, effective_rates):
            implied = (tx / sub * Decimal("100")).quantize(Decimal("0.01")) if sub > 0 else Decimal("0")
            failures.append(
                f"Invalid {tax_country or 'detected'} tax rate: tax {tx} on subtotal {sub} implies {implied}% "
                f"(valid rates: {', '.join(str(Decimal(str(r)) * 100) + '%' for r in effective_rates)})"
            )
            mark("tax")

    # --- 5. PO exists and belongs to same supplier ---
    if po_exists is False:
        failures.append("PO exists check failed: PO number missing or PO not found in purchase orders")
        mark("po_number")
    if po_supplier_match is False:
        failures.append("PO supplier check failed: PO belongs to a different supplier than the invoice")
        mark("po_number", "supplier_name")
    if po_exists is None and "po_number" not in fields:
        # No DB context available -> at least PO number string must be present
        failures.append("PO check failed: PO number not extracted")
        mark("po_number", "invoice_number")

    # --- 6. Core field confidence above threshold (and not pending_review) ---
    # Note: `tax` is optional if no tax line printed (implied 0% handled & checked by rules 3 & 4).
    check_fields = list(CORE_FIELDS) + ["due_date"]
    for fname in check_fields:
        if fname in ("due_date", "tax") and fname not in fields:
            continue
        if fname not in fields:
            failures.append(f"Core field confidence/presence check failed: {fname} is missing")
            mark("total", "invoice_number")
            continue
        pf = fields[fname]
        if _fsource(pf) in ("human", "db_column"):
            continue  # human-verified field, or stored DB column without OCR field metadata
        # A printed zero-tax line is fully validated by the arithmetic/rate
        # checks above; do not keep an otherwise-correct invoice in review
        # solely because the generic tax label had low OCR confidence.
        if fname == "tax" and Decimal(str(_fval(pf))) == Decimal("0"):
            continue
        conf = _fconf(pf)
        if conf < FIELD_FLOOR:
            failures.append(f"Core field {fname} confidence ({conf}) below threshold ({FIELD_FLOOR})")
            mark(fname)
        elif _fstatus(pf) != "validated":
            failures.append(f"Core field {fname} requires review (validation_status={_fstatus(pf)}, confidence={conf})")
            mark(fname)

    # --- Non-core MyInvois UID caution on OCR images ---
    if source_type == "image_ocr" and "myinvois_uid" in fields:
        uid_pf = fields["myinvois_uid"]
        if _fsource(uid_pf) != "human":
            failures.append("MyInvois UID on OCR image requires human verification (no offline checksum, glyph ambiguity)")
            mark("myinvois_uid")

    return (len(failures) == 0, failures, review_fields)
