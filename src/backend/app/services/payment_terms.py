"""Payment terms extraction, derivation and PO contract-term comparison (Stage 2 Task 4).

Pure deterministic logic, Decimal/date only. Reuses parse_payment_terms_days / compute_due_date
from payment_deadlines.py.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Optional

from app.services.payment_deadlines import compute_due_date, parse_payment_terms_days

_TERM_PAT = re.compile(
    r"(net\s*\d+(?:\s*eom)?|\d+\s*days?(?:\s*eom)?|\bCOD\b|cash\s+on\s+delivery|due\s+(?:on|upon)\s+receipt|\bimmediate\b)",
    re.I,
)


def _canonicalize_term(match_text: str) -> Optional[str]:
    t = match_text.strip()
    low = t.lower()
    if re.fullmatch(r"cod", low) or "cash on delivery" in low:
        return "COD"
    if "receipt" in low or low == "immediate":
        return "Due on Receipt" if "receipt" in low else "Immediate"
    m = re.match(r"net\s*(\d+)(\s*eom)?$", low)
    if m:
        return f"Net {int(m.group(1))}" + (" EOM" if m.group(2) else "")
    m = re.match(r"(\d+)\s*days?(\s*eom)?$", low)
    if m:
        return f"Net {int(m.group(1))}" + (" EOM" if m.group(2) else "")
    return None


def extract_payment_terms(text: str) -> Optional[str]:
    """Extract payment terms from invoice text -> canonical 'Net 30', 'COD', etc."""
    if not text:
        return None
    # 1. Labelled terms line (Payment Terms: ..., Terms: ..., Term: ...)
    label_pat = re.compile(r"\b(?:payment\s*terms?|terms?)\s*[:#\-]\s*(.+)$", re.I)
    for ln in text.splitlines():
        m = label_pat.search(ln)
        if m:
            tail = m.group(1)
            tm = _TERM_PAT.search(tail)
            if tm:
                c = _canonicalize_term(tm.group(1))
                if c:
                    return c
    # 2. Fallback: explicit 'Net X' anywhere (strong pattern) or standalone COD line
    m_net = re.search(r"\bnet\s*(\d{1,3})(\s*eom)?\b", text, re.I)
    if m_net:
        return f"Net {int(m_net.group(1))}" + (" EOM" if m_net.group(2) else "")
    for ln in text.splitlines():
        ls = ln.strip()
        if ls.upper() == "COD" or re.fullmatch(r"(?i)terms?\s+COD\.?", ls):
            return "COD"
    return None


def resolve_terms_and_due_date(
    terms: Optional[str],
    due_date: Optional[date],
    invoice_date: Optional[date],
) -> tuple[Optional[str], Optional[date]]:
    """Return (payment_terms, due_date) deriving whichever is missing from the other."""
    t = terms.strip() if isinstance(terms, str) and terms.strip() else None
    dd = due_date

    if t and dd is None and invoice_date is not None:
        dd = compute_due_date(invoice_date, t)
    elif not t and dd is not None and invoice_date is not None:
        days = (dd - invoice_date).days
        if days <= 0:
            t = "COD" if days == 0 else t
        else:
            t = f"Net {days}"

    return t, dd


def check_contract_deviation(
    inv_terms: Optional[str],
    due_date: Optional[date],
    invoice_date: Optional[date],
    po_terms: Optional[str],
) -> Optional[dict[str, Any]]:
    """Return contract_deviation issue if invoice terms or due date are shorter than PO terms."""
    po_days = parse_payment_terms_days(po_terms)
    if po_days is None:
        return None

    reasons = []

    inv_term_days = parse_payment_terms_days(inv_terms)
    if inv_terms and inv_term_days is not None and inv_term_days < po_days:
        reasons.append(f"invoice payment terms '{inv_terms}' ({inv_term_days} days) shorter than PO terms '{po_terms}' ({po_days} days)")

    if due_date is not None and invoice_date is not None:
        days_diff = (due_date - invoice_date).days
        expected_po_due = compute_due_date(invoice_date, po_terms)
        if days_diff < po_days or (expected_po_due is not None and due_date < expected_po_due and days_diff <= po_days):
            reasons.append(
                f"due date {due_date.isoformat()} ({days_diff} days from invoice date) earlier than PO terms "
                f"'{po_terms}' ({po_days} days, expected {expected_po_due.isoformat() if expected_po_due else '-'})"
            )

    if not reasons:
        return None

    return {
        "type": "contract_deviation",
        "reason": "Supplier is asking for payment earlier than agreed: " + "; ".join(reasons),
        "assigned_role": "manager",
        "recommended_resolution": "Request invoice correction to agreed PO payment terms or approve revised terms explicitly",
    }
