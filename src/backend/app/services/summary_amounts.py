"""Read the totals area (subtotal / tax / total) the same way for every layout.

Why this exists: subtotal/tax/total were read by two parsers with different label lists,
number patterns and locale guesses, and the first parser's answer always won even when it
did not add up. This module reads each layout row once (label + amount in the same row,
amounts taken cell by cell), skips tax-registration lines, and picks the combination where
subtotal + tax = total. ``reconcile_summary_fields`` only replaces the current values when
they are inconsistent and this reading is consistent, so documents that already read
correctly are untouched.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Optional

from app.services.document_blocks import DocumentRead, TextBlock
from app.services.money_locale import parse_money_decimal
from app.services.label_synonyms import is_identifier_label
from app.services.tax_text_parse import _COMP_PATS, _TOTAL_TAX_LABEL_RE, _WHT_RE

_TOTAL_RE = re.compile(
    r"grand\s*total|total\s*(?:due|payable|amount|to\s*pay|inc\.?|incl\.?|including|ttc|brutto|\(inc)|"
    r"amount\s*(?:due|payable)|balance\s*due|invoice\s*total|net\s*[àa]\s*payer|rechnungsbetrag|gesamtbetrag|"
    r"endbetrag|bruttosumme|te\s*betalen|celkem\s*k\s*úhradě|att\s*betala|総合計|請求金額|合計|合计|^\s*total\b",
    re.I,
)
_SUBTOTAL_RE = re.compile(
    r"sub\s*-?\s*total|net\s*(?:amount|subtotal|value)|total\s*(?:excl\.?|excluding|before|ex\.?|net|\(ex)|"
    r"taxable\s*(?:value|amount)|amount\s*before\s*tax|total\s*ht|montant\s*ht|nettobetrag|nettosumme|"
    r"zwischensumme|subtotaal|totaal\s*excl|sous-total|základ\s+daně|小計|小计|税抜",
    re.I,
)
_NET_TOTAL_RE = re.compile(r"\bnet\s*total\b", re.I)
_GENERIC_TAX_RE = re.compile(r"\btax\b", re.I)
# Registration-number lines carry long digit runs that must never be read as amounts.
_NUM_IN_CELL = re.compile(r"-?\(?\d[\d.,\s]*\d\)?|-?\d")


def number_style(rows: list[TextBlock]) -> str:
    """Number format of the document (see money_locale.document_number_style)."""
    from app.services.money_locale import document_number_style
    return document_number_style("\n".join(r.text for r in rows))


def _is_identifier_row(text: str) -> bool:
    return is_identifier_label(text)


def _cells(doc: DocumentRead, row: TextBlock) -> list[TextBlock]:
    from app.services.table_extraction import row_cells
    return row_cells(doc, row)


def _row_amount(doc: DocumentRead, row: TextBlock, style: str) -> Optional[Decimal]:
    """Rightmost money amount in the row, read per cell; percentages and digits glued to letters ignored."""
    found = _row_amounts(doc, row, style)
    return found[-1] if found else None


def _row_amounts(doc: DocumentRead, row: TextBlock, style: str) -> list[Decimal]:
    """Every money amount in the row, left to right (same reading rules as ``_row_amount``)."""
    found: list[Decimal] = []
    for cell in _cells(doc, row):
        t = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", cell.text)
        for m in _NUM_IN_CELL.finditer(t):
            start, end = m.span()
            if (start > 0 and t[start - 1].isalpha()) or (end < len(t) and t[end].isalpha()):
                continue  # e.g. DE811569869, T1234…, SB-2
            d = parse_money_decimal(m.group(0), style=style)
            if d is not None:
                found.append(d)
    return found


def _role(label_text: str) -> Optional[str]:
    if _TOTAL_TAX_LABEL_RE.search(label_text):
        return "tax_total"
    if _SUBTOTAL_RE.search(label_text):
        return "subtotal"
    if _TOTAL_RE.search(label_text):
        return "total"
    if _NET_TOTAL_RE.search(label_text):
        return "net_total"
    if _WHT_RE.search(label_text):
        return None
    if any(pat.search(label_text) for _, pat, _ in _COMP_PATS) or _GENERIC_TAX_RE.search(label_text):
        if "invoice" in label_text.lower():
            return None
        return "tax"
    return None


def read_summary_amounts(doc: DocumentRead) -> dict[str, Any]:
    rows = list(doc.rows)
    style = number_style(rows)
    cands: list[tuple[str, Decimal, TextBlock]] = []
    for row in rows:
        text = row.text
        if _is_identifier_row(text):
            continue
        label = re.sub(r"\([^)]*\)", " ", text)            # "(ex GST)" / "(inc GST)" is not a tax line
        label = re.split(r"-?\d", label, maxsplit=1)[0]    # label = text before the first digit
        role = _role(label)
        if role is None:
            continue
        amt = _row_amount(doc, row, style)
        if amt is None:
            continue
        cands.append((role, amt, row))

    def first(role):
        return next(((a, b) for r, a, b in cands if r == role), None)

    def last(role):
        return next(((a, b) for r, a, b in reversed(cands) if r == role), None)

    total = last("total")
    subtotal = first("subtotal")
    net_total = first("net_total")
    if subtotal is None and net_total is not None and total is not None:
        subtotal = net_total              # "Net total" before a grand total is the pre-tax amount
    elif total is None and net_total is not None:
        total = net_total
    tax_total = last("tax_total")
    tax_rows = [(a, b) for r, a, b in cands if r == "tax"]
    # One "Total" row printing net, tax and gross side by side ("Total  889,20  88,92  978,12"):
    # read it as subtotal / tax / total only when the arithmetic proves it (net + tax = gross).
    if total is not None and subtotal is None and tax_total is None and not tax_rows:
        amts = _row_amounts(doc, total[1], style)
        if len(amts) >= 3 and amts[-3] > 0 and amts[-2] >= 0 and abs(amts[-3] + amts[-2] - amts[-1]) <= Decimal("0.02"):
            subtotal = (amts[-3], total[1])
            tax_total = (amts[-2], total[1])
            total = (amts[-1], total[1])
    if tax_total is not None:
        tax = tax_total
    elif tax_rows:
        tax = (sum((a for a, _ in tax_rows), Decimal("0")), tax_rows[0][1])
    else:
        tax = None

    out: dict[str, Any] = {"style": style, "tax_rows": 0 if tax_total is not None else len(tax_rows)}
    for name, v in (("subtotal", subtotal), ("tax", tax), ("total", total)):
        if v is not None:
            out[name] = v
    out["consistent"] = (
        all(k in out for k in ("subtotal", "tax", "total"))
        and abs(out["subtotal"][0] + out["tax"][0] - out["total"][0]) <= Decimal("0.02")
    )
    return out


def _consistent(sub, tax, total) -> bool:
    try:
        return sub is not None and tax is not None and total is not None and \
            abs(Decimal(str(sub)) + Decimal(str(tax)) - Decimal(str(total))) <= Decimal("0.02")
    except Exception:
        return False


def reconcile_summary_fields(fields: dict, doc: DocumentRead) -> dict:
    """Replace subtotal/tax/total only when the current values don't add up and the row reading does."""
    from app.services.field_parser import ParsedField
    from app.services.money_locale import money2

    cur = {k: (fields[k].value if k in fields else None) for k in ("subtotal", "tax", "total")}
    if _consistent(cur["subtotal"], cur["tax"], cur["total"]):
        return fields
    s = read_summary_amounts(doc)
    if not s.get("consistent"):
        return fields
    src = "pdf_text" if doc.source_type == "digital_pdf" else "ocr"
    for k in ("subtotal", "tax", "total"):
        val, blk = s[k]
        # A tax summed from several printed tax rows is computed, not printed: mark it as a rule value.
        field_src = "rule" if (k == "tax" and s.get("tax_rows", 0) > 1) else src
        fields[k] = ParsedField(k, money2(val), Decimal("0"), field_src, blk)
    return fields
