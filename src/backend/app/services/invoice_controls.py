"""The catalogue of invoice control checks and the one place that turns them into exceptions.

Upload (``documents.create_invoice_from_document``), process/approve
(``documents.apply_record_control_checks``), the re-check (``recheck_controls``) and the
re-evaluation after a field correction (``documents.correct_invoice_field``) used to build these
exceptions themselves, each with its own wording and its own copy of the rule. Each check now
lives here once and returns a *finding* (plain data, no database writes); ``apply_findings``
writes findings as open exceptions. Which checks a path runs is still that path's decision.

A finding is a dict: ``type``, ``reason``, ``assigned_role``, ``recommended_resolution``.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable, Optional

Finding = dict[str, Any]


def _finding(type_: str, reason: str, role: str, resolution: str) -> Finding:
    return {"type": type_, "reason": reason, "assigned_role": role, "recommended_resolution": resolution}


# --- Supplier and purchase order ----------------------------------------------------------------

def unknown_supplier_finding() -> Finding:
    return _finding(
        "unknown_supplier", "Invoice supplier is not linked/verified against supplier master data", "controller",
        "Confirm supplier identity via supplier master before matching/approving",
    )


def missing_po_finding(po_reference: Optional[str] = None) -> Finding:
    reason = (
        f"PO reference '{po_reference}' on invoice not found in purchase orders"
        if po_reference else "Invoice has no linked purchase order (PO number missing or not found)"
    )
    return _finding("missing_po", reason, "controller", "Link invoice to an existing PO or obtain PO reference from supplier")


def po_supplier_finding(po: Any, supplier_id: Any, supplier_name: Optional[str], po_supplier_name: Optional[str]) -> Optional[Finding]:
    """supplier_mismatch when the PO belongs to another supplier (or the invoice supplier is unverified)."""
    from app.services.supplier_identity import check_po_supplier_consistency
    return check_po_supplier_consistency(po, supplier_id, supplier_name, po_supplier_name)


def contract_finding(invoice_terms: Optional[str], due_date: Any, invoice_date: Any, po: Any) -> Optional[Finding]:
    """contract_deviation when the invoice's payment terms differ from the PO's."""
    if po is None:
        return None
    from app.services.payment_terms import check_contract_deviation
    return check_contract_deviation(invoice_terms, due_date, invoice_date, po.payment_terms)


# --- Tax, duplicates, extraction -----------------------------------------------------------------

def tax_finding(verdict: dict[str, Any]) -> Optional[Finding]:
    """incorrect_tax from an ``invoice_assessment`` verdict (assess_tax or assess_stored_invoice)."""
    if not verdict or not verdict.get("tax_issues"):
        return None
    reason = verdict.get("reason") or ("Incorrect tax: " + "; ".join(i["detail"] for i in verdict["tax_issues"]))
    if verdict.get("engine") == "global" and verdict.get("country"):
        resolution = f"Verify {verdict['country']} tax rate/regime and tax amount with supplier"
    else:
        resolution = "Verify printed SST rate and tax amount with supplier; obtain corrected invoice before matching"
    return _finding("incorrect_tax", reason, "manager", resolution)


def duplicate_finding(dup: dict[str, Any]) -> Optional[Finding]:
    """duplicate_invoice from ``matching.check_duplicate_invoice``'s result."""
    if not dup or not dup.get("hard_block"):
        return None
    return _finding(
        "duplicate_invoice", f"Duplicate of invoice {dup['best_match_number']} (same supplier and invoice number)",
        "controller", "Reject duplicate or have controller/admin mark 'not_duplicate' with comment",
    )


def extraction_finding(failures: Iterable[str], pending_fields: Iterable[str] = ()) -> Optional[Finding]:
    """extraction_uncertainty when gate checks failed or fields still await review."""
    failures, pending_fields = list(failures), list(pending_fields)
    if failures:
        reason = "Extraction review required — failed check(s): " + "; ".join(failures)
    elif pending_fields:
        reason = "Extraction review required — fields still pending_review: " + ", ".join(pending_fields)
    else:
        return None
    return _finding(
        "extraction_uncertainty", reason, "controller",
        "Review highlighted fields against source document; confirm or correct each before matching",
    )


# --- Writing ---------------------------------------------------------------------------------------

def apply_findings(
    db: Any,
    invoice: Any,
    findings: Iterable[Optional[Finding]],
    *,
    amount_at_risk: Optional[Decimal] = None,
    overwrite_reason: bool = True,
) -> list[Any]:
    """Write each finding as an open exception (idempotent per type). ``None`` entries are skipped."""
    from app.services.exception_helpers import upsert_open_exception

    risk = Decimal(str(invoice.total or 0)) if amount_at_risk is None else amount_at_risk
    written = []
    for f in findings:
        if not f:
            continue
        written.append(upsert_open_exception(
            db, invoice.org_id, invoice.id, f["type"], f["reason"],
            amount_at_risk=risk, assigned_role=f.get("assigned_role") or "controller",
            recommended_resolution=f.get("recommended_resolution"),
            overwrite_reason=overwrite_reason and not f.get("keep_existing_reason", False),
        ))
    return written
