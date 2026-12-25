"""The single tax/arithmetic decision for an extracted invoice.

Before this module the verdict was computed in four different ways: the upload flow chose the
Malaysian or the global tax validator inline, the extraction gate applied its own "tax / subtotal
must equal one valid rate" rule (which rejects correct multi-rate invoices), and the buyer
self-test kit and the benchmarks called the global validator with fewer inputs than the app.
Every caller now asks ``assess_tax`` and gets the same answer for the same document.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Optional

# Issue types that mean "the tax itself is wrong" (as opposed to arithmetic or unreadable fields).
TAX_ISSUE_TYPES = ("incorrect_tax", "tax_id_format_invalid")


def _line_dicts(line_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"line_no": i + 1, "description": l.get("description"), "qty": l.get("qty"), "uom": l.get("uom"),
         "unit_price": l.get("unit_price"), "amount": l.get("amount")}
        for i, l in enumerate(line_items or [])
    ]


def assess_tax(
    *,
    subtotal: Optional[Decimal],
    tax: Optional[Decimal],
    total: Optional[Decimal],
    line_items: list[dict[str, Any]],
    full_text: str,
    tax_id: Optional[str] = None,
    invoice_date: Any = None,
    printed_tax_rate: Optional[Decimal] = None,
) -> dict[str, Any]:
    """Return the tax verdict for one invoice.

    Keys: engine ('MY' | 'global' | None), country, currency, jurisdiction, verdict
    ('pass' | 'flag' | 'review' | 'not_checked'), issues (all), tax_issues (TAX_ISSUE_TYPES only),
    reason (human-readable, set when tax_issues), regime_unverified (bool).
    """
    from app.services.documents import detect_currency_code_global
    from app.services.jurisdiction import detect_jurisdiction
    from app.services.tax_engine import validate_invoice_global
    from app.services.tax_validation import validate_invoice_tax_and_math

    full_text = full_text or ""
    tax = Decimal("0") if tax is None else Decimal(str(tax))
    detected_currency = detect_currency_code_global(full_text)   # None when the text names no currency
    currency = detected_currency or "MYR"
    j_det = detect_jurisdiction(
        full_text, currency=currency if currency != "MYR" else None,
        tax_id=tax_id or None, invoice_date=invoice_date,
    )
    is_my = j_det["country"] == "MY" or (
        j_det["country"] is None
        and (detected_currency == "MYR" or bool(re.search(r"\bRM\s*[\d.]", full_text, re.I)) or bool(tax_id))
    )
    lines = _line_dicts(line_items)
    out: dict[str, Any] = {
        "engine": None, "country": j_det.get("country"), "currency": currency, "jurisdiction": j_det,
        "verdict": "not_checked", "issues": [], "tax_issues": [], "reason": "", "regime_unverified": False,
    }

    if is_my:
        out["engine"] = "MY"
        if line_items and subtotal is not None and total is not None:
            tv = validate_invoice_tax_and_math(
                {"subtotal": subtotal, "tax": tax, "total": total, "freight": Decimal("0"), "tax_rate": printed_tax_rate},
                lines, printed_tax_rate=printed_tax_rate, doc_text=full_text,
            )
            out["issues"] = list(tv["issues"])
            out["tax_issues"] = [i for i in tv["issues"] if i["type"] == "incorrect_tax"]
            out["verdict"] = "flag" if tv["issues"] else "pass"
            if out["tax_issues"]:
                out["reason"] = "Incorrect tax: " + "; ".join(i["detail"] for i in out["tax_issues"])
        return out

    real_extraction = bool(line_items) or len(full_text.strip()) >= 30
    if real_extraction and (subtotal is not None or tax or total is not None):
        out["engine"] = "global"
        g = validate_invoice_global(
            {"subtotal": subtotal, "tax": tax, "total": total, "freight": Decimal("0"),
             "tax_rate": printed_tax_rate, "currency": currency},
            lines, currency=currency, tax_id=tax_id or None, invoice_date=invoice_date,
            doc_text=full_text, printed_tax_rate=printed_tax_rate,
        )
        out["country"] = g.get("country") or out["country"]
        out["verdict"] = g["verdict"]
        out["issues"] = list(g.get("issues", []))
        out["review_reasons"] = list(g.get("review_reasons", []))
        if g["verdict"] == "flag":
            out["tax_issues"] = [i for i in out["issues"] if i["type"] in TAX_ISSUE_TYPES]
            if out["tax_issues"]:
                out["reason"] = f"Incorrect tax ({g.get('country')} / {currency}): " + "; ".join(
                    i["detail"] for i in out["tax_issues"][:6])
        elif g["verdict"] == "review":
            out["regime_unverified"] = True
    return out


def assess_extracted(fields: dict[str, Any], line_items: list[dict[str, Any]], full_text: str) -> dict[str, Any]:
    """assess_tax with the inputs derived exactly as the upload flow derives them.

    ``fields`` maps field name -> value (or an object with ``.value``). Used by the buyer
    self-test kit and the benchmarks so they measure the decision the app makes.
    """
    from datetime import date

    from app.services.supplier_identity import extract_sst_or_tax_id
    from app.services.tax_validation import extract_printed_tax_rate

    def val(name):
        v = fields.get(name)
        return getattr(v, "value", v)

    def dec(name):
        v = val(name)
        return None if v in (None, "") else Decimal(str(v))

    inv_date = None
    if val("invoice_date"):
        try:
            inv_date = date.fromisoformat(str(val("invoice_date")))
        except ValueError:
            inv_date = None
    out = assess_tax(
        subtotal=dec("subtotal"), tax=dec("tax"), total=dec("total"), line_items=line_items,
        full_text=full_text, tax_id=extract_sst_or_tax_id(full_text or ""), invoice_date=inv_date,
        printed_tax_rate=extract_printed_tax_rate(full_text or ""),
    )
    out.setdefault("review_reasons", [])
    return out


def is_malaysian_stored(invoice: Any) -> bool:
    """Regime of a saved invoice, from the currency and country stored at upload by ``assess_tax``."""
    currency = getattr(invoice, "currency", None)
    country = getattr(invoice, "tax_country", None)
    return (currency in (None, "MYR") and country in (None, "MY")) or (country == "MY" and currency == "MYR")


def assess_stored_invoice(
    invoice: Any,
    lines: list[Any],
    *,
    doc_text: Optional[str] = None,
    printed_tax_rate: Optional[Decimal] = None,
) -> dict[str, Any]:
    """The tax decision for an invoice that is already saved.

    Used by process/approve (``documents.apply_record_control_checks``), the re-check
    (``recheck_controls``) and the re-evaluation after a field correction, so all three give the
    same verdict for the same invoice. Same keys as ``assess_tax``; ``raw`` holds the engine result.
    """
    from app.services.tax_engine import validate_invoice_global
    from app.services.tax_validation import validate_invoice_tax_and_math

    rate = printed_tax_rate if printed_tax_rate is not None else getattr(invoice, "tax_rate", None)
    out: dict[str, Any] = {
        "engine": None, "country": getattr(invoice, "tax_country", None),
        "currency": getattr(invoice, "currency", None), "verdict": "not_checked", "issues": [],
        "tax_issues": [], "reason": "", "regime_unverified": False, "raw": None,
    }
    subtotal, total, tax = invoice.subtotal, invoice.total, invoice.tax
    if is_malaysian_stored(invoice):
        if subtotal is not None and (lines or total is not None or doc_text):
            out["engine"] = "MY"
            tv = validate_invoice_tax_and_math(invoice, lines, printed_tax_rate=rate, doc_text=doc_text or None)
            out["raw"] = tv
            out["issues"] = list(tv["issues"])
            out["tax_issues"] = [i for i in tv["issues"] if i["type"] == "incorrect_tax"]
            out["verdict"] = "flag" if tv["issues"] else "pass"
    elif subtotal is not None or tax:
        out["engine"] = "global"
        g = validate_invoice_global(
            invoice, lines, doc_text=doc_text or None, currency=invoice.currency,
            invoice_date=invoice.invoice_date, printed_tax_rate=rate,
        )
        out["raw"] = g
        out["country"] = g.get("country") or out["country"]
        out["verdict"] = g["verdict"]
        out["issues"] = list(g.get("issues", []))
        if g["verdict"] == "flag":
            out["tax_issues"] = [i for i in out["issues"] if i["type"] in TAX_ISSUE_TYPES]
        elif g["verdict"] == "review":
            out["regime_unverified"] = True
    if out["tax_issues"]:
        out["reason"] = "Incorrect tax: " + "; ".join(i["detail"] for i in out["tax_issues"])
    return out
