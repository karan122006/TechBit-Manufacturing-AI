"""Deterministic supplier identity verification (Stage 2 Task 2).

Order of matching:
  1. SST number / tax ID exact match (but never overrides a conflicting/near-miss printed name)
  2. Exact normalised name match
  3. Fuzzy name score via rapidfuzz (MIT) — NEVER auto-links on fuzzy alone.

Only exact identifier (consistent with name) or exact name match links automatically.
Lookalike near-miss names raise `unknown_supplier` assigned to controller.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier

NEAR_MISS_FUZZY_THRESHOLD = 75.0

COMPANY_SUFFIX_TOKENS = {"sdn", "bhd", "berhad", "sendirian"}


def norm_company_name(name: Optional[str]) -> str:
    """Normalise company name for exact comparison (case/punctuation/whitespace-insensitive)."""
    if not name:
        return ""
    s = re.sub(r"[^a-z0-9 ]+", " ", str(name).lower())
    return re.sub(r"\s+", " ", s).strip()


def norm_identifier(val: Optional[str]) -> str:
    if not val:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(val).upper())


def compute_bank_fingerprint(account_number: str) -> str:
    """SHA-256 hex fingerprint of an account number's digits."""
    digits = re.sub(r"\D", "", str(account_number or ""))
    return hashlib.sha256(digits.encode("utf-8")).hexdigest()


def extract_sst_or_tax_id(text: str) -> Optional[str]:
    """Extract SST / tax registration number from invoice text deterministically."""
    if not text:
        return None
    # 1. Standard Malaysian SST registration format e.g. W10-1808-10000002 / S10-1808-12345678
    m_fmt = re.search(r"\b([WS]\d{2}-\d{4}-\d{6,10})\b", text, re.I)
    if m_fmt:
        return m_fmt.group(1).upper()
    # 2. Labelled SST No / SST ID / GST No / Tax ID
    patterns = [
        r"sst\s*(?:no|number|id|reg(?:istration)?)?\.?\s*[:#\-]\s*([A-Z0-9][A-Z0-9\-/]{4,29})",
        r"(?:gst|vat)\s*(?:no|number|id|reg(?:istration)?)\.?\s*[:#\-]\s*([A-Z0-9][A-Z0-9\-/]{4,29})",
        r"tax\s*(?:id|no|number|registration)\s*[:#\-]\s*([A-Z0-9][A-Z0-9\-/]{4,29})",
    ]
    for pat in patterns:
        for ln in text.splitlines():
            m = re.search(pat, ln, re.I)
            if m:
                val = m.group(1).strip(" .,;-")
                # Reject phone-like numbers starting with area code prefix '03' etc.
                if not re.match(r"^0\d[-\s]", val) and norm_identifier(val):
                    return val
    return None


def extract_bank_account(text: str) -> Optional[str]:
    """Extract bank account number (digits only) if invoice prints bank account details."""
    if not text:
        return None
    pat = re.compile(
        r"(?:bank\s*(?:account|a/c|acct)\s*(?:no|number)?|account\s*(?:no|number)|a/c\s*no\.?|acc\s*(?:no|number)\.?)"
        r"\s*[:#\-]?\s*([0-9][0-9\s\-]{6,26}[0-9])",
        re.I,
    )
    for ln in text.splitlines():
        if "sst" in ln.lower() and "account" not in ln.lower():
            continue
        m = pat.search(ln)
        if m:
            digits = re.sub(r"\D", "", m.group(1))
            if 8 <= len(digits) <= 20:
                return digits
    return None


def _name_score(a_norm: str, supplier: Supplier) -> float:
    candidates = [supplier.display_name, supplier.legal_name]
    best = 0.0
    for c in candidates:
        nc = norm_company_name(c)
        if nc and a_norm:
            best = max(best, float(fuzz.ratio(a_norm, nc)))
    return best


def _exact_name_match(name_norm: str, suppliers: list[Supplier]) -> Optional[Supplier]:
    target_key = re.sub(r"[^a-z0-9]", "", name_norm)
    for s in suppliers:
        names = [norm_company_name(s.display_name)]
        if s.legal_name:
            names.append(norm_company_name(s.legal_name))
        if name_norm and name_norm in names:
            return s
        if target_key and any(re.sub(r"[^a-z0-9]", "", n) == target_key for n in names if n):
            return s
    return None


def resolve_supplier_identity(
    db: Session,
    org_id: UUID,
    supplier_name: Optional[str],
    sst_value: Optional[str] = None,
    full_text: str = "",
) -> dict[str, Any]:
    """Resolve supplier without ever auto-linking fuzzy/lookalike matches.

    Returns {"supplier_id", "method", "sst_value", "issues": [...], "fuzzy_score"}.
    Issues have: type, reason, assigned_role, recommended_resolution.
    """
    suppliers = (
        db.query(Supplier)
        .filter(Supplier.org_id == org_id, Supplier.is_active == True)  # noqa: E712
        .all()
    )
    sst = (sst_value or extract_sst_or_tax_id(full_text) or "").strip() or None
    sst_key = norm_identifier(sst)

    sst_matches: list[Supplier] = []
    if sst_key:
        for s in suppliers:
            keys = [norm_identifier(s.sst_number), norm_identifier(s.tax_id), norm_identifier(getattr(s, "gstin_number", None))]
            if sst_key in [k for k in keys if k]:
                sst_matches.append(s)
    sst_match = sst_matches[0] if sst_matches else None

    name_norm = norm_company_name(supplier_name)
    name_match = _exact_name_match(name_norm, suppliers) if name_norm else None

    best_fuzzy_sup = None
    best_fuzzy_score = 0.0
    if name_norm:
        for s in suppliers:
            sc = _name_score(name_norm, s)
            if sc > best_fuzzy_score:
                best_fuzzy_score = sc
                best_fuzzy_sup = s

    issues: list[dict[str, Any]] = []
    linked_id: Optional[UUID] = None
    method = "none"

    def add_issue(exc_type: str, reason: str, rec: Optional[str] = None):
        issues.append({
            "type": exc_type,
            "reason": reason,
            "assigned_role": "controller",
            "recommended_resolution": rec or "Investigate supplier identity manually before linking or approving",
        })

    if sst_match and name_match:
        if sst_match.id == name_match.id:
            linked_id = sst_match.id
            method = "sst_and_name_exact"
        else:
            add_issue(
                "supplier_mismatch",
                f"Supplier identifiers disagree: name '{supplier_name}' matches '{name_match.display_name}' "
                f"but SST/tax ID ({sst}) belongs to '{sst_match.display_name}'",
            )
    elif sst_match and not name_match:
        if not name_norm:
            linked_id = sst_match.id
            method = "sst_exact"
        else:
            sim_to_sst = _name_score(name_norm, sst_match)
            if sim_to_sst >= NEAR_MISS_FUZZY_THRESHOLD and best_fuzzy_sup and best_fuzzy_sup.id == sst_match.id:
                # Near-miss name resembling SST holder (e.g. 'Syner' vs 'Sinar') — never auto-link
                add_issue(
                    "unknown_supplier",
                    f"Name resembles existing supplier {sst_match.display_name} — possible impersonation",
                    "Verify supplier identity and SST number directly with the known supplier",
                )
                add_issue(
                    "supplier_mismatch",
                    f"Supplier identifiers disagree: printed name '{supplier_name}' differs from SST/tax ID holder "
                    f"'{sst_match.display_name}' (name/SST score {sim_to_sst:.1f})",
                )
            elif sim_to_sst >= NEAR_MISS_FUZZY_THRESHOLD:
                # Name resembles SST holder (near threshold tie) -> still impersonation risk
                add_issue(
                    "unknown_supplier",
                    f"Name resembles existing supplier {sst_match.display_name} — possible impersonation",
                )
                add_issue(
                    "supplier_mismatch",
                    f"Supplier identifiers disagree: printed name '{supplier_name}' vs SST holder '{sst_match.display_name}'",
                )
            else:
                # Completely different name vs SST identifier -> identifiers disagree
                add_issue(
                    "supplier_mismatch",
                    f"Supplier identifiers disagree: printed name '{supplier_name}' does not match SST/tax ID holder "
                    f"'{sst_match.display_name}'",
                )
                if best_fuzzy_sup and best_fuzzy_score >= NEAR_MISS_FUZZY_THRESHOLD:
                    add_issue(
                        "unknown_supplier",
                        f"Name resembles existing supplier {best_fuzzy_sup.display_name} — possible impersonation",
                    )
    elif name_match and not sst_match:
        linked_id = name_match.id
        method = "name_exact"
    else:
        # No exact identifier and no exact name match — fuzzy never auto-links
        if best_fuzzy_sup and best_fuzzy_score >= NEAR_MISS_FUZZY_THRESHOLD:
            add_issue(
                "unknown_supplier",
                f"Name resembles existing supplier {best_fuzzy_sup.display_name} — possible impersonation",
                "Confirm legal entity name; do not auto-correct lookalike supplier names",
            )
        else:
            add_issue(
                "unknown_supplier",
                f"Unknown supplier: '{supplier_name or '(name not read)'}' does not match any supplier in master data",
                "Create supplier master record after verification or correct supplier name manually",
            )

    return {
        "supplier_id": linked_id,
        "method": method,
        "sst_value": sst,
        "issues": issues,
        "fuzzy_score": best_fuzzy_score,
    }


def check_bank_detail_change(supplier: Optional[Supplier], bank_account: Optional[str]) -> Optional[dict[str, Any]]:
    """Return bank_detail_change issue if invoice bank account differs from stored fingerprint/last4."""
    if supplier is None or not bank_account:
        return None
    digits = re.sub(r"\D", "", str(bank_account))
    if len(digits) < 8:
        return None

    fp = (supplier.bank_fingerprint or "").strip()
    last4 = (supplier.bank_last4 or "").strip()
    differs = False
    if fp:
        if len(fp) == 64 and re.fullmatch(r"[0-9a-fA-F]{64}", fp):
            differs = compute_bank_fingerprint(digits) != fp.lower()
        else:
            fp_digits = re.sub(r"\D", "", fp)
            if len(fp_digits) >= 8:
                differs = fp_digits != digits
            else:
                differs = fp_digits[-4:] != digits[-4:]
    elif last4:
        differs = digits[-4:] != last4[-4:]

    if differs:
        masked = f"****{digits[-4:]}"
        return {
            "type": "bank_detail_change",
            "reason": f"Bank account on invoice ({masked}) differs from stored supplier bank fingerprint for {supplier.display_name}",
            "assigned_role": "controller",
            "recommended_resolution": "Verify bank account change independently with known supplier contact before updating master",
        }
    return None


def check_po_supplier_consistency(
    po: Optional[PurchaseOrder],
    supplier_id: Optional[UUID],
    supplier_name: Optional[str],
    po_supplier_name: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """If PO belongs to a different supplier than invoice, return supplier_mismatch issue."""
    if po is None:
        return None
    po_sid = po.supplier_id
    po_sname = po_supplier_name or str(po_sid)
    if supplier_id is not None and po_sid is not None and supplier_id != po_sid:
        return {
            "type": "supplier_mismatch",
            "reason": f"PO {po.po_number} belongs to a different supplier ({po_sname}) than the invoice supplier ({supplier_name or supplier_id})",
            "assigned_role": "controller",
            "recommended_resolution": "Check PO number and supplier on invoice; link to correct PO or obtain corrected invoice",
        }
    if supplier_id is None and po_sid is not None:
        return {
            "type": "supplier_mismatch",
            "reason": f"PO {po.po_number} belongs to {po_sname}, but invoice supplier '{supplier_name or '(unknown)'}' is not verified/linked",
            "assigned_role": "controller",
            "recommended_resolution": "Resolve supplier identity mismatch before matching against this PO",
        }
    return None
