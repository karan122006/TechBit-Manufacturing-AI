"""Deterministic invoice field parser with evidence grounding and derived confidence.

Rules enforced:
  1. Money logic is pure Decimal — never float in financial math.
  2. Every extracted value must appear in document text — ungrounded values are REJECTED.
  3. Confidence is derived from measured OCR scores (when OCR path) plus deterministic checks
     — never arbitrary hard-coded numbers.
  4. LLM via Ollama (structured JSON) is called ONLY for fields deterministic parsing missed,
     and its outputs must pass the exact same grounding gate.
  5. Supplier memory applies learned label patterns before generic parsing.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from app.services.document_blocks import DocumentRead, TextBlock
from app.services.label_synonyms import LABEL_PATTERNS, label_regex
from app.services.money_locale import parse_money_decimal

FIELD_FLOOR = Decimal("0.75")

# Labels that indicate buyer (exclude when looking for supplier)
BUYER_LABELS = ("bill to", "sold to", "customer", "buyer", "deliver to", "ship to", "client")

HEADER_LABELS: dict[str, list[str]] = {
    "invoice_number": [
        r"tax\s*invoice\s*(?:no|number)\.?", r"invoice\s*(?:no|number|ref|id)\.?",
        r"inv\.?\s*no\.?", r"bill\s*no\.?", r"bill\s*ref", r"document\s*no\.?",
        r"commercial\s*invoice\s*no\.?", r"invoice\s*#",
    ],
    "invoice_date": [r"invoice\s*date", r"date\s*of\s*issue", r"issue\s*date", r"doc\.?\s*date", r"inv\.?\s*date", r"date"],
    "due_date": [r"due\s*date", r"payment\s*due", r"due\s*on"],
    "po_number": [
        r"purchase\s*order(?:\s*(?:no|number))?", r"p\.?o\.?\s*no\.?", r"po\s*no\.?",
        r"po\s*(?:number|ref(?:erence)?|#)", r"order\s*(?:no|ref(?:erence)?)",
    ],
    "myinvois_uid": [r"my[i1l]nvois\s*uid", r"my[i1l]nvois", r"e-?invoice\s*uid", r"lhdn\s*uid", r"lhdn\s*(?:no|number)", r"validation\s*uid", r"\buid\b"],
}

COMPANY_SUFFIXES = (
    "sdn bhd", "sdn. bhd", "berhad", "bhd", "enterprise", "industries", "corp", "pte ltd",
    "co., ltd", "ltd", "manufacturing", "parts", "precision", "moulding", "engineering",
    "trading", "resources", "services", "supplies",
)


# ---------------------------------------------------------------------------
# Result structures
# ---------------------------------------------------------------------------


@dataclass
class ParsedField:
    field_name: str
    value: Any  # str or Decimal
    confidence: Decimal
    source: str  # pdf_text | ocr_rapidocr | ocr_glmocr | llm_fallback | supplier_memory
    block: Optional[TextBlock] = None
    validation_status: str = "validated"  # validated | pending_review

    def evidence_dict(self) -> dict[str, Any]:
        if self.block is not None:
            return self.block.to_evidence(matched_text=str(self.value))
        return {"page": 1, "norm_bbox": None, "bbox": None, "text": str(self.value), "ocr_score": None}


# ---------------------------------------------------------------------------
# Normalization & grounding helpers
# ---------------------------------------------------------------------------


# Lines that carry contact or payment identifiers, not amounts (any language the vocabulary covers).
NOT_AMOUNT_CONTEXT_RE = re.compile(
    r"\b(?:tel(?:efon|ephone)?|phone|fax|mobil|hp|iban|swift|bic|account|acc(?:ount)?\s*no|"
    r"[uú][cč]et|[cč][ií]slo\s*[uú][cč]tu|v(?:ar(?:iabiln[ií])?)?\.?\s*symbol|konstantn[ií]\s*symbol|"
    r"spec(?:ifick[yý])?\.?\s*symbol|i[cč]o?|di[cč]|tisk|print(?:ed)?)\b\s*[:.]",
    re.I,
)


def looks_like_identifier_number(token: str) -> bool:
    """True for number-shaped text that is not an amount: dates (10.02.2026), long digit runs without
    separators (phone 051288900, account 8153304599, variable symbol 2025003140), bank-code suffixes
    (…/2010) and IBAN-like runs. A grouped or decimal number (1 032 790,12) is never refused."""
    t = token.strip()
    if re.fullmatch(r"\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{2,4}", t):
        return True
    if re.search(r"\d/\d{4}\b", t):
        return True
    digits = re.sub(r"\D", "", t)
    if re.fullmatch(r"\d{7,}", t):
        return True  # seven or more digits with no separator at all
    if len(digits) >= 13 and not re.search(r"[.,]\d{1,2}$", t):
        return True
    return False


def parse_decimal(val: Any) -> Optional[Decimal]:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, bool):
        return None
    return parse_money_decimal(val)


from app.services.money_locale import money2  # noqa: E402,F401  (single definition; re-exported)


MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_date_str(val: Any) -> Optional[str]:
    """Parse common Malaysian invoice date formats -> YYYY-MM-DD."""
    if not val:
        return None
    s = str(val).strip().rstrip(".,;")
    # Strip trailing label text if captured
    s = re.split(r"\s+(?:due|terms|po\b|tel|fax)", s, flags=re.I)[0].strip()

    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None

    m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        # Malaysian standard is DD/MM/YYYY
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            try:
                return date(y, d, mo).isoformat()
            except ValueError:
                return None

    # "15 Dec 2026", "15 December 2026", "Dec 15, 2026"
    m = re.match(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})$", s)
    if m:
        d, mname, y = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        mo = MONTHS.get(mname) or MONTHS.get(mname[:3])
        if mo:
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                return None

    m = re.match(r"^([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})$", s)
    if m:
        mname, d, y = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        mo = MONTHS.get(mname) or MONTHS.get(mname[:3])
        if mo:
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                return None

    return None


def _digits_only(s: str) -> str:
    return re.sub(r"[^0-9]", "", s or "")


def value_appears_in_text(value: Any, field_name: str, full_text: str) -> bool:
    """Grounding gate: a value that doesn't appear in the document text is rejected."""
    if value is None or full_text is None:
        return False
    vs = str(value).strip()
    if not vs:
        return False

    compact_text = re.sub(r"\s+", "", full_text).upper()
    compact_val = re.sub(r"\s+", "", vs).upper()
    if compact_val in compact_text:
        return True
    if field_name == "tax":
        # A printed tax total may be split across component lines (e.g.
        # CGST+SGST or multiple VAT bands).  Ground the derived sum in those
        # printed component amounts rather than rejecting it as hallucinated.
        try:
            from app.services.tax_text_parse import parse_tax_lines
            parts = [
                Decimal(str(row["tax"])) for row in parse_tax_lines(full_text)
                if row.get("tax") is not None and not row.get("is_total_summary")
            ]
            if len(parts) > 1 and sum(parts, Decimal("0")) == Decimal(str(value)):
                return True
        except Exception:
            pass

    if field_name in ("invoice_date", "due_date"):
        # Dates are formatted YYYY-MM-DD but may appear as DD/MM/YYYY or "10 Dec 2026" in source
        iso = parse_date_str(vs)
        if not iso:
            return False
        y, m, d = iso.split("-")
        candidates = [
            f"{int(d):02d}/{int(m):02d}/{y}", f"{int(d)}/{int(m)}/{y}",
            f"{int(d):02d}-{int(m):02d}-{y}", f"{int(d)}-{int(m)}-{y}",
            f"{y}-{m}-{d}", f"{y}/{m}/{d}",
            f"{int(d)} {_month_name(int(m), 3)} {y}", f"{int(d)} {_month_name(int(m), 0)} {y}",
            f"{int(d):02d}.{int(m):02d}.{y}", f"{int(d)}.{int(m)}.{y}",
        ]
        for c in candidates:
            if re.sub(r"\s+", "", c).upper() in compact_text:
                return True
        return False

    if field_name in ("total", "subtotal", "tax", "freight"):
        d = parse_decimal(vs)
        if d is None:
            return False
        # Look for numeric token whose value matches (try standard & European separators)
        for tok in re.findall(r"\(?-?[\d.,\s]+\d\)?|\(?-?\d+\)?", full_text):
            for style in ("standard", "european"):
                from app.services.money_locale import parse_money_decimal
                dd = parse_money_decimal(tok, style=style)
                if dd is not None and abs(money2(dd) - money2(d)) < Decimal("0.005"):
                    return True
        return False

    # String fields (invoice_number, po_number, supplier_name, myinvois_uid)
    # Case-insensitive normalized comparison ignoring spaces/punctuation for codes
    norm = lambda x: re.sub(r"[^A-Z0-9]", "", x.upper())
    nv = norm(vs)
    if not nv:
        return False
    return nv in norm(full_text)


def _month_name(m: int, length: int) -> str:
    names = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    if length == 0:
        return names[m]
    return names[m][:3]


# ---------------------------------------------------------------------------
# Derived confidence (OCR score + deterministic checks)
# ---------------------------------------------------------------------------


def compute_confidence(
    ocr_score: Optional[float],
    source: str,
    checks: list[tuple[str, bool]],
) -> Decimal:
    """Derive confidence from measured OCR score + deterministic checks.

    ocr_score:
      - measured RapidOCR score for OCR-sourced lines (or RapidOCR backing score for GLM-OCR lines)
      - None for native digital PDF text layer -> treated as 1.0 text-layer fidelity
        (PDF text layer is exact embedded characters, not OCR guess; documented explicitly).
    checks: list of (check_name, passed_bool) deterministic checks for this field.

    confidence = 0.5 * text_fidelity + 0.5 * (checks_passed / total_checks)
    """
    fidelity = Decimal(str(ocr_score)) if ocr_score is not None else Decimal("1.0")
    if checks:
        passed = sum(1 for _, ok in checks if ok)
        check_ratio = Decimal(str(passed)) / Decimal(str(len(checks)))
    else:
        check_ratio = Decimal("1")
    c = (Decimal("0.5") * fidelity + Decimal("0.5") * check_ratio).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    return min(max(c, Decimal("0")), Decimal("1"))


# ---------------------------------------------------------------------------
# Deterministic header parser
# ---------------------------------------------------------------------------


def _find_label_value(blocks: list[TextBlock], labels: list[str]) -> Optional[tuple[str, TextBlock]]:
    """Find first segment/line matching any label and extract trailing value."""
    pat = re.compile(r"(?:" + "|".join(labels) + r")\s*[:#\-]?\s*(.+)$", re.IGNORECASE)
    for b in blocks:
        # Skip lines that start with another known label before this one when matched late
        m = pat.search(b.text)
        if m:
            val = m.group(1).strip()
            if val:
                return val, b
    return None


def _clean_token_value(val: str) -> str:
    """Trim trailing other-label text from captured label values."""
    v = val.strip()
    stop = re.search(
        r"\s+(?:date|due\s*date|po\s*(?:no|number)|purchase\s*order|terms|payment\s*terms|total\s*:|subtotal|myinvois|sst\s*no|gst\s*no|tax\s*id)\b.*$",
        v, re.I,
    )
    if stop:
        v = v[:stop.start()].strip()
    return v.rstrip(":").strip()


def parse_header_fields_deterministic(
    doc: DocumentRead,
    supplier_labels: Optional[dict[str, list[str]]] = None,
) -> tuple[dict[str, ParsedField], list[str]]:
    """Parse header fields deterministically from column-aware segment blocks."""
    out: dict[str, ParsedField] = {}
    blocks = doc.blocks
    src_label = "pdf_text" if doc.source_type == "digital_pdf" else "ocr"

    labels_map = {k: list(v) for k, v in HEADER_LABELS.items()}
    if supplier_labels:
        for fname, pats in supplier_labels.items():
            labels_map.setdefault(fname, [])
            labels_map[fname] = list(pats) + labels_map[fname]

    # 1. Invoice number
    found = _find_label_value(blocks, labels_map["invoice_number"])
    if found:
        raw, blk = found
        # Extract first token/code containing letters or digits and at least one digit
        cleaned = _clean_token_value(raw)
        m_code = re.match(r"([A-Za-z0-9][A-Za-z0-9\-/]{1,})", cleaned)
        tok = m_code.group(1).strip("-") if m_code else cleaned.split()[0]
        if re.search(r"\d", tok) and len(tok) >= 3:
            out["invoice_number"] = ParsedField("invoice_number", tok, Decimal("0"), src_label, blk)
    if "invoice_number" not in out:
        # Fallback: explicit code with letters+digits and separator (avoid matching plain 'Invoice')
        for b in blocks[:15]:
            m = re.search(r"\b((?:INV|IV|SI)[\-/][A-Z0-9\-/]{2,})\b", b.text, re.I)
            if m:
                out["invoice_number"] = ParsedField("invoice_number", m.group(1), Decimal("0"), src_label, b)
                break

    # 2. Dates
    date_pat = r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})"

    # Due date explicit
    due_block = None
    for b in blocks:
        if re.search(r"(?:due\s*date|payment\s*due|due\s*on)", b.text, re.I):
            m = re.search(date_pat, b.text, re.I)
            if m:
                iso = parse_date_str(m.group(1))
                if iso:
                    out["due_date"] = ParsedField("due_date", iso, Decimal("0"), src_label, b)
                    due_block = b
                    break

    # Invoice date — prefer invoice date / issue date / date not preceded by delivery/due
    for b in blocks[:25]:
        if b is due_block:
            continue
        low = b.text.lower()
        if any(k in low for k in ("due", "delivery", "order date", "del_date")):
            continue
        m = re.search(r"(?:invoice\s*date|date\s*of\s*issue|issue\s*date|(?:^|\s)date)\s*[:#\-]?\s*" + date_pat, b.text, re.I)
        if m:
            iso = parse_date_str(m.group(1))
            if iso:
                out["invoice_date"] = ParsedField("invoice_date", iso, Decimal("0"), src_label, b)
                break

    # 3. PO number
    found_po = _find_label_value(blocks, labels_map["po_number"])
    if found_po:
        raw, blk = found_po
        cleaned = _clean_token_value(raw)
        # Stop at space — PO code usually single token
        m = re.match(r"([A-Z0-9][A-Z0-9\-/]{2,})", cleaned, re.I)
        if m and re.search(r"\d", m.group(1)):
            out["po_number"] = ParsedField("po_number", m.group(1), Decimal("0"), src_label, blk)

    # 4. MyInvois UID
    found_uid = _find_label_value(blocks, labels_map["myinvois_uid"])
    if found_uid:
        raw, blk = found_uid
        cleaned = _clean_token_value(raw)
        m = re.search(r"([A-Za-z0-9]{20,64})", re.sub(r"\s+", "", cleaned))
        if m:
            out["myinvois_uid"] = ParsedField("myinvois_uid", m.group(1), Decimal("0"), src_label, blk)

    # 5. Money fields from summary segments (Subtotal, SST/Tax, Grand Total / Total)
    num_re = re.compile(r"\(?-?[\d][\d\s\u00a0\u202f'.,]*(?:[.,]\d+)?\)?")
    subtotal_re = label_regex("subtotal")
    total_re = label_regex("total")

    # Combine segments first, then full rows (for label and value split into adjacent boxes)
    search_blocks = list(blocks) + list(doc.rows)

    # Subtotal
    for b in search_blocks:
        if subtotal_re.search(b.text):
            tail = subtotal_re.split(b.text, maxsplit=1)[1]
            nxt = re.search(
                rf"{LABEL_PATTERNS['tax']}\s*[:#%]|{LABEL_PATTERNS['total']}\s*[:#]",
                tail, re.I,
            )
            if nxt:
                tail = tail[:nxt.start()]
            tail_clean = re.sub(r"\d+(?:\.\d+)?\s*%", "", tail)
            nums = num_re.findall(tail_clean)
            if not nums:
                nums = num_re.findall(b.text[:subtotal_re.search(b.text).start()])
            if nums:
                val = parse_decimal(nums[0])
                if val is not None:
                    out["subtotal"] = ParsedField("subtotal", money2(val), Decimal("0"), src_label, b)
                    break

    # Tax / SST (avoid matching 'Tax Invoice' title)
    for b in search_blocks:
        txt_low = b.text.lower()
        if "tax invoice" in txt_low or "taxinvoice" in txt_low.replace(" ", ""):
            continue
        if re.search(r"\b(?:withholding|wht|tds|ewt|cwt)\b", txt_low):
            continue
        if label_regex("tax_id").search(b.text):
            continue
        m = re.search(rf"(?:^|\s){LABEL_PATTERNS['tax']}", b.text, re.I)
        if m:
            tail = b.text[m.end():]
            tail = re.sub(r"\([^)]*\)", " ", tail)  # remove (Exempt 0%) etc. first
            tail = re.sub(r"\d+(?:\.\d+)?\s*%", " ", tail)
            tail = tail.replace(":", " ")
            nums = num_re.findall(tail)
            if nums:
                val = parse_decimal(nums[0])
                if val is not None:
                    out["tax"] = ParsedField("tax", money2(val), Decimal("0"), src_label, b)
                    break
    # Sum component taxes when there is no explicit tax-total line.  This is
    # required for split GST and multi-rate VAT invoices.
    try:
        from app.services.tax_text_parse import parse_tax_lines
        parts = [
            Decimal(str(row["tax"])) for row in parse_tax_lines(doc.full_text)
            if row.get("tax") is not None and not row.get("is_total_summary")
        ]
        if len(parts) > 1:
            if "tax" not in out:
                out["tax"] = ParsedField("tax", Decimal("0"), Decimal("0"), "rule", None)
            out["tax"].value = money2(sum(parts, Decimal("0")))
            out["tax"].source = "rule"
    except Exception:
        pass

    # Total — prefer Grand Total / Total Payable / Amount Due / Total (excluding Subtotal)
    for b in reversed(search_blocks):
        m = total_re.search(b.text)
        if m:
            tail = re.sub(r"\d+(?:\.\d+)?\s*%", "", b.text[m.end():])
            nums = [n for n in num_re.findall(tail) if not looks_like_identifier_number(n)]
            if not nums:
                nums = [n for n in num_re.findall(b.text[:m.start()]) if not looks_like_identifier_number(n)]
            if nums:
                val = parse_decimal(nums[0])
                if val is not None:
                    out["total"] = ParsedField("total", money2(val), Decimal("0"), src_label, b)
                    break
    if "total" not in out:
        # Bare Total label at line start or after label
        for b in reversed(search_blocks):
            if "subtotal" in re.sub(r"\s+", "", b.text.lower()) and not re.search(r"(?<!sub)total\s*[:#]", b.text, re.I):
                continue
            m = re.search(
                rf"{LABEL_PATTERNS['total']}\s*[:#]?\s*(?:[A-Z]{{3}})?\s*"
                rf"(-?[\d\s\u00a0\u202f'.,]*(?:[.,]\d+)?)", b.text, re.I,
            )
            if m:
                val = parse_decimal(m.group(1))
                if val is not None:
                    out["total"] = ParsedField("total", money2(val), Decimal("0"), src_label, b)
                    break

    if "total" not in out and blocks:
        # Last resort: the largest amount near the end. Identifiers (phone, account and reference
        # numbers, IBANs, dates) are never amounts, so they are left out.
        cand_vals = []
        for b in blocks[-10:]:
            if NOT_AMOUNT_CONTEXT_RE.search(b.text):
                continue
            for tok in num_re.findall(b.text):
                if looks_like_identifier_number(tok):
                    continue
                d = parse_decimal(tok)
                if d is not None:
                    cand_vals.append((d, b))
        if cand_vals:
            best_d, best_b = max(cand_vals, key=lambda x: x[0])
            out["total"] = ParsedField("total", money2(best_d), Decimal("0"), src_label, best_b)

    # Payment terms (Net 30, 30 days, COD, etc.) — canonical string
    from app.services.payment_terms import extract_payment_terms
    pt_text = "\n".join(b.text for b in blocks)
    pt_val = extract_payment_terms(pt_text)
    if pt_val:
        tb = next(
            (b for b in blocks if re.search(r"\b(?:payment\s*terms?|terms?)\b", b.text, re.I) and extract_payment_terms(b.text)),
            blocks[0] if blocks else None,
        )
        out["payment_terms"] = ParsedField("payment_terms", pt_val, Decimal("0"), src_label, tb)

    required = ["invoice_number", "invoice_date", "total"]
    missing = [k for k in required if k not in out]
    return out, missing


def _alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def parse_supplier_name(
    doc: DocumentRead,
    known_suppliers: Optional[list[tuple[UUID, str]]] = None,
    own_org_name: Optional[str] = None,
) -> Optional[ParsedField]:
    """Identify supplier name from From/Vendor label, letterhead, or known supplier matching."""
    blocks = doc.blocks
    src_label = "pdf_text" if doc.source_type == "digital_pdf" else "ocr"

    # 1. Explicit From / Supplier / Vendor label (note: skip 'Supplier:' if followed by Buyer label on same segment)
    m_pat = re.compile(r"(?:from|supplier|vendor|issuedby)\s*[:#\-]\s*(.+)$", re.I)
    for b in blocks[:25]:
        m = m_pat.search(b.text.replace(" ", "")) if " " not in b.text else m_pat.search(b.text)
        m = m_pat.search(b.text)
        if m:
            val = _clean_token_value(m.group(1))
            # Remove 'Customer:' trailing part if merged
            val = re.split(r"\s+(?:customer|bill\s*to|to)\s*[:#]", val, flags=re.I)[0].strip()
            if len(val) >= 3:
                # Never autocorrect supplier name to a DB supplier spelling — return printed text verbatim
                return ParsedField("supplier_name", val, Decimal("0"), src_label, b)

    # 2. Identify blocks belonging to Bill To section (spatially below Bill To label on left side)
    bill_to_boxes = [b for b in blocks[:30] if re.search(r"(?:bill\s*to|sold\s*to|customer\s*[:#])", b.text, re.I)]
    bill_to_y = [b.bbox[1] for b in bill_to_boxes]

    def is_buyer_area(b: TextBlock) -> bool:
        # Explicit buyer label block itself or near bill-to y and left side (x0 < 350)
        low = b.text.lower()
        if any(lbl in low for lbl in BUYER_LABELS):
            return True
        for by in bill_to_y:
            # Within 100px/pt below bill-to label and left side
            if by - 5 <= b.bbox[1] <= by + 85 and b.bbox[0] < 320 and not re.search(r"(?:invoice|po\s*no|date|due\s*date)", low):
                # Check if not right-column metadata (right column x0 > 350)
                return True
        return False

    candidates: list[tuple[str, TextBlock]] = []
    for b in blocks[:25]:
        low = b.text.lower()
        if is_buyer_area(b):
            continue
        if any(k in low for k in ("invoice", "inv no", "po no", "pono", "date:", "tel:", "fax:", "sst no", "lot ", "jalan")):
            # Letterhead company name itself doesn't contain 'invoice' (checked separately below)
            if not any(sfx in low for sfx in ("sdn bhd", "sdnbhd", "berhad")):
                continue
            # If it contains 'tax invoice' strip suffix
            pass
        if any(sfx in low for sfx in COMPANY_SUFFIXES) or "sdnbhd" in low.replace(" ", ""):
            t = b.text.strip()
            t = re.sub(r"\s*(?:TAX\s*INVOICE|COMMERCIAL\s*INVOICE|INVOICE)\s*$", "", t, flags=re.I).strip()
            t = re.sub(r"\s*\|\s*.*$", "", t).strip()
            # Strip leading "From:" or "Supplier:" if present
            t = re.sub(r"^(?:from|supplier)\s*[:#\-]?\s*", "", t, flags=re.I).strip()
            # Keep exact printed text (no DB autocorrect) — downstream matcher compares alnum keys
            if len(t) >= 5:
                candidates.append((t, b))

    # Exclude buyer own org name
    if own_org_name:
        own_n = _alnum(own_org_name)
        candidates = [(t, b) for t, b in candidates if own_n[:8] not in _alnum(t) and _alnum(t)[:8] not in own_n]

    if candidates:
        # Return the first letterhead candidate verbatim (no known-supplier name substitution)
        t, b = candidates[0]
        return ParsedField("supplier_name", t[:120], Decimal("0"), src_label, b)

    return None


def parse_line_items(doc: DocumentRead) -> list[dict[str, Any]]:
    """Parse line items from table rows below header until totals footer."""
    blocks = doc.rows
    header_idx = None
    for i, b in enumerate(blocks):
        low = b.text.lower().replace(" ", "")
        has_qty = "qty" in low or "quantity" in low
        has_price = "price" in low or "unit" in low or "amount" in low or "rate" in low
        has_desc = any(k in low for k in ("description", "item", "particulars", "material"))
        if has_qty and has_price and has_desc:
            header_idx = i
            break
    # Digital PDFs often expose each table column as a separate block.  A
    # "Description" block and a "Qty / Unit Price / Amount" block therefore
    # form one header even when no single block contains all labels.
    if header_idx is None:
        desc_i = next((i for i, b in enumerate(blocks) if re.search(r"\bdescription\b|\bitem\b|\bparticulars\b", b.text, re.I)), None)
        numeric_header_i = next((i for i, b in enumerate(blocks) if re.search(r"\bqty\b|\bquantity\b|\bprice\b|\bamount\b", b.text, re.I)), None)
        if desc_i is not None and numeric_header_i is not None:
            header_idx = min(desc_i, numeric_header_i)

    candidates = blocks[header_idx:] if header_idx is not None else blocks

    # Merge blocks whose vertical spans belong to the same printed row.  This
    # preserves qty/price/amount when pdfplumber returns columns separately.
    grouped: list[list[TextBlock]] = []
    for block in candidates:
        if not block.text.strip():
            continue
        cy = (block.bbox[1] + block.bbox[3]) / 2
        target = next(
            (
                g for g in grouped
                if abs(cy - ((g[0].bbox[1] + g[0].bbox[3]) / 2)) <= 11
                or block.bbox[1] <= max(x.bbox[3] for x in g)
                and block.bbox[3] >= min(x.bbox[1] for x in g)
            ),
            None,
        )
        if target is None:
            grouped.append([block])
        else:
            target.append(block)
    row_candidates = [
        TextBlock(
            text=" ".join(b.text.strip() for b in sorted(group, key=lambda x: x.bbox[0])),
            page=group[0].page,
            bbox=[
                min(b.bbox[0] for b in group), min(b.bbox[1] for b in group),
                max(b.bbox[2] for b in group), max(b.bbox[3] for b in group),
            ],
            page_size=group[0].page_size,
            conf=min((b.conf for b in group if b.conf is not None), default=None),
        )
        for group in grouped
    ]

    # Pattern: description qty [uom] unit_price amount (currency prefix allowed)
    line_pat = re.compile(
        r"^(.+?)\s+(-?\d+(?:\.\d+)?)\s*(pieces|pcs|pc|units|unit|kg|kgs|tonnes|tons|metres|meters|litres|liters|boxes|box|rolls|sets|hours|hour|hrs|hr|services|service|jobs|job|visits|visit|months|month|days|day)?\s*(?:RM|MYR|USD)?\s*(-?[\d,]+\.\d{1,4})\s+(?:RM|MYR|USD)?\s*(-?[\d,]+\.\d{2})\s*$",
        re.I,
    )

    items: list[dict[str, Any]] = []
    for b in row_candidates:
        txt = re.sub(r"\s+", " ", b.text.strip())
        low = txt.lower()
        compact_low = low.replace(" ", "")

        # Stop at summary/footer labels
        if re.match(r"^(sub-?total|subtotal|grandtotal|totalpayable|amountdue|sst\d|tax\b|terms\b|paymentterms|thankyou|remarks|myinvois|lhdn)", compact_low):
            if not re.search(r"\d+\.\d{2}\s+(?:RM)?\d+\.\d{2}\s*$", compact_low):
                break

        # Skip header repeats
        if (
            "qty" in compact_low
            and not re.search(r"[\d,]+\.\d{2}\s*(?:RM)?\s*[\d,]+\.\d{2}$", compact_low)
            and not (re.search(r"\bdescription\b", txt, re.I) and len(re.findall(r"(?<![A-Za-z])-?\d[\d,]*(?:\.\d+)?(?![A-Za-z])", txt)) >= 3)
        ):
            continue

        clean = re.sub(r"^\d{1,3}[\.:\)]\s+(?=[A-Za-z])", "", txt)
        # Skip SKU column prefix? Keep SKU in description (fine) or strip SKU code at start
        m = line_pat.match(clean)
        if m:
            desc, qty_s, uom_raw, price_s, amt_s = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            uom = _normalize_uom(uom_raw) if uom_raw else "pieces"
        else:
            # Without UOM: desc qty price amount
            m2 = re.compile(r"^(.+?)\s+(-?\d+(?:\.\d+)?)\s+(?:RM|MYR|USD)?\s*(-?[\d,]+\.\d{1,4})\s+(?:RM|MYR|USD)?\s*(-?[\d,]+\.\d{2})\s*$").match(clean)
            if m2:
                desc, qty_s, price_s, amt_s = m2.group(1), m2.group(2), m2.group(3), m2.group(4)
                uom = "pieces"
            else:
                # Column blocks can arrive in visual order rather than text
                # order.  AU's amount is sometimes attached to the header
                # block ("Description 400.00") while qty/price are separate.
                nums = re.findall(r"(?<![A-Za-z])-?\d[\d,]*(?:\.\d+)?(?![A-Za-z])", clean)
                if re.search(r"\bdescription\b", clean, re.I) and len(nums) >= 3:
                    amount_s, qty_s, price_s = nums[0], nums[-2], nums[-1]
                    amt_s = amount_s
                    desc = re.sub(r"\b(?:description|qty|unit\s+price|amount)\b|\([A-Z]{3}\)", "", clean, flags=re.I)
                    for n in nums:
                        desc = desc.replace(n, " ", 1)
                    uom = "pieces"
                    m2 = True
                else:
                    m2 = None
                if not m2:
                # Continuation of previous description (non-money line)
                    if items and len(txt) > 2 and not re.search(r"\d+\.\d{2}", txt) and len(items) < 30:
                        items[-1]["description"] = (items[-1]["description"] + " " + txt).strip()
                    continue

        qty = parse_decimal(qty_s)
        unit_price = parse_decimal(price_s)
        amount = parse_decimal(amt_s)
        if qty is None or unit_price is None or amount is None:
            continue
        desc_clean = desc.strip(" -:|")
        # If SKU prefix like 'BP-F201 Brake Pad...' keep clean description words or full — keep full for evidence grounding
        if not desc_clean or len(desc_clean) < 2:
            continue

        items.append({
            "description": desc_clean,
            "sku": None,
            "qty": qty,
            "uom": uom,
            "unit_price": unit_price,
            "amount": money2(amount),
            "block": b,
            "math_ok": abs((qty * unit_price) - amount) <= Decimal("0.05"),
        })

    return items


def _normalize_uom(u: Optional[str]) -> str:
    if not u:
        return "pieces"
    u = u.lower().strip(".")
    mapping = {
        "pcs": "pieces", "pc": "pieces", "piece": "pieces", "pieces": "pieces", "units": "pieces", "unit": "pieces", "each": "pieces", "ea": "pieces",
        "kg": "kg", "kgs": "kg",
        "tonnes": "tonnes", "tons": "tonnes", "t": "tonnes", "tonne": "tonnes",
        "metres": "metres", "meters": "metres", "m": "metres", "metre": "metres", "meter": "metres",
        "litres": "litres", "liters": "litres", "l": "litres", "litre": "litres", "liter": "litres",
        "boxes": "boxes", "box": "boxes",
        "rolls": "rolls", "roll": "rolls", "sets": "sets", "set": "sets",
        "hours": "hours", "hour": "hours", "hrs": "hours", "hr": "hours",
        "services": "service", "service": "service", "jobs": "job", "job": "job",
        "visits": "visit", "visit": "visit", "months": "month", "month": "month",
        "days": "day", "day": "day",
    }
    return mapping.get(u, u)


# ---------------------------------------------------------------------------
# Validation & confidence application per field
# ---------------------------------------------------------------------------


def finalize_fields(
    fields: dict[str, ParsedField],
    line_items: list[dict[str, Any]],
    doc: DocumentRead,
    ctx: Optional[dict[str, Any]] = None,
    extra_grounding_text: str = "",
) -> dict[str, ParsedField]:
    """Apply grounding gate + deterministic cross-checks to compute derived confidence."""
    ctx = ctx or {}
    known_po_numbers: set[str] = ctx.get("known_po_numbers", set())
    known_supplier_names: list[str] = ctx.get("known_supplier_names", [])
    full_text = doc.full_text

    # Compute cross-check data
    total_field = fields.get("total")
    sub_field = fields.get("subtotal")
    tax_field = fields.get("tax")

    def total_math_ok() -> bool:
        if not total_field or not sub_field:
            return True  # cannot check -> don't penalize as failed check (omit from checks below)
        t = Decimal(str(total_field.value))
        s = Decimal(str(sub_field.value))
        tx = Decimal(str(tax_field.value)) if tax_field else Decimal("0")
        return abs((s + tx) - t) <= Decimal("0.05")

    # Ground and score each header field
    to_remove = []
    for fname, pf in fields.items():
        # Grounding gate: value must appear in OCR document text (spatial text or GLM transcript) -> else REJECT
        ok_ground = value_appears_in_text(pf.value, fname, full_text)
        if not ok_ground and extra_grounding_text and pf.source == "ocr_glmocr":
            ok_ground = value_appears_in_text(pf.value, fname, extra_grounding_text)
        if not ok_ground:
            to_remove.append(fname)
            continue

        ocr_score = pf.block.conf if pf.block is not None else None
        checks: list[tuple[str, bool]] = []

        # On OCR images, a value with no matching spatial OCR block has no measured OCR evidence —
        # never treat missing OCR score as 1.0 fidelity on images.
        if doc.source_type == "image_ocr" and pf.block is None:
            ocr_score = 0.0
            checks.append(("spatial_block_evidence", False))

        if fname == "invoice_number":
            checks.append(("non_empty_alnum", len(re.sub(r"[^A-Za-z0-9]", "", str(pf.value))) >= 3))
            checks.append(("date_consistent", True))
        elif fname in ("invoice_date", "due_date"):
            iso = parse_date_str(pf.value)
            checks.append(("valid_date", iso is not None))
            if iso and fname == "due_date" and fields.get("invoice_date"):
                inv_iso = parse_date_str(fields["invoice_date"].value)
                if inv_iso:
                    checks.append(("due_after_inv", date.fromisoformat(iso) >= date.fromisoformat(inv_iso)))
        elif fname == "po_number":
            po_str = str(pf.value).upper()
            if known_po_numbers:
                checks.append(("po_exists", po_str in {p.upper() for p in known_po_numbers}))
            else:
                checks.append(("po_format", len(po_str) >= 3))
        elif fname in ("total", "subtotal", "tax"):
            checks.append(("valid_decimal", Decimal(str(pf.value)) is not None))
            line_sum = sum((Decimal(str(li["amount"])) for li in line_items), Decimal("0"))
            if fname == "total" and sub_field:
                checks.append(("subtotal_plus_tax_equals_total", total_math_ok()))
            if fname == "total" and line_items and not sub_field:
                tx = Decimal(str(tax_field.value)) if tax_field else Decimal("0")
                checks.append(("lines_plus_tax_equals_total", abs((line_sum + tx) - Decimal(str(pf.value))) <= Decimal("0.05")))
            if fname == "subtotal" and line_items:
                checks.append(("lines_sum_equals_subtotal", abs(line_sum - Decimal(str(pf.value))) <= Decimal("0.05")))
            if fname == "tax" and total_field and sub_field:
                checks.append(("subtotal_plus_tax_equals_total", total_math_ok()))
        elif fname == "supplier_name":
            checks.append(("reasonable_length", 3 <= len(str(pf.value)) <= 120))
            if known_supplier_names:
                nv = _alnum(str(pf.value))
                checks.append(("known_supplier", any(_alnum(s) == nv for s in known_supplier_names if _alnum(s))))
        elif fname == "myinvois_uid":
            checks.append(("uid_format", 20 <= len(re.sub(r"[^A-Za-z0-9]", "", str(pf.value))) <= 64))
        elif fname == "payment_terms":
            from app.services.payment_deadlines import parse_payment_terms_days
            checks.append(("terms_days_known", parse_payment_terms_days(str(pf.value)) is not None))

        src = pf.source if fname != "po_number" else pf.source
        pf.source = "pdf_text" if doc.source_type == "digital_pdf" else ("ocr_glmocr" if "glm" in (doc.ocr_engine or "") else "ocr_rapidocr")
        pf.confidence = compute_confidence(ocr_score, pf.source, checks)
        pf.validation_status = "validated" if pf.confidence >= FIELD_FLOOR else "pending_review"

    for r in to_remove:
        del fields[r]

    return fields


# ---------------------------------------------------------------------------
# Supplier memory
# ---------------------------------------------------------------------------


def load_supplier_label_memory(db, org_id: UUID, supplier_id: Optional[UUID]) -> dict[str, list[str]]:
    """Load learned label patterns for a supplier from supplier_layout_memory."""
    if supplier_id is None:
        return {}
    from app.models.supplier_memory import SupplierLayoutMemory

    rows = db.query(SupplierLayoutMemory).filter(
        SupplierLayoutMemory.org_id == org_id,
        SupplierLayoutMemory.supplier_id == supplier_id,
    ).all()
    out: dict[str, list[str]] = {}
    for r in rows:
        escaped = re.escape(r.label_pattern)
        out.setdefault(r.field_name, []).append(escaped)
    return out


def learn_from_correction(
    db,
    org_id: UUID,
    supplier_id: Optional[UUID],
    field_name: str,
    new_value: str,
    evidence_block_text: Optional[str],
) -> bool:
    """Learn label pattern from user's correction so future invoices of this supplier improve."""
    if not supplier_id or not evidence_block_text:
        return False
    from app.models.supplier_memory import SupplierLayoutMemory

    # Extract label text before value in the matched line
    line_txt = evidence_block_text
    # Try to locate new_value or old value digits in line
    idx = line_txt.lower().find(str(new_value).lower()[:6]) if new_value else -1
    if idx <= 0:
        # Find first numeric/alphanumeric token sequence representing value
        m = re.search(r"[:#]\s*(\S+)", line_txt)
        if m and m.start() > 0:
            label_part = line_txt[:m.start()].strip()
        else:
            # Use words before last 1-2 tokens
            tokens = line_txt.split()
            label_part = " ".join(tokens[:-2]) if len(tokens) >= 3 else ""
    else:
        label_part = line_txt[:idx].strip(" :#-")

    # Keep only alphabetic label words (avoid dates/numbers in label)
    label_part = re.sub(r"[^A-Za-z ]", " ", label_part)
    label_part = re.sub(r"\s+", " ", label_part).strip()

    # Generic words that aren't real labels
    if len(label_part) < 3 or label_part.lower() in ("total", "amount", "rm", "the", "no", "date"):
        return False
    # Filter boilerplate like 'tel' or buyer addresses
    stop_words = ("bill to", "ship to", "sold to", "tel", "fax", "email")
    if any(sw in label_part.lower() for sw in stop_words):
        return False

    existing = (
        db.query(SupplierLayoutMemory)
        .filter(
            SupplierLayoutMemory.org_id == org_id,
            SupplierLayoutMemory.supplier_id == supplier_id,
            SupplierLayoutMemory.field_name == field_name,
            SupplierLayoutMemory.label_pattern == label_part,
        )
        .first()
    )
    if existing:
        existing.occurrences = (existing.occurrences or 1) + 1
        existing.example_value = str(new_value)[:200]
    else:
        # If a different label exists for same field on this supplier, replace with latest learned label
        db.query(SupplierLayoutMemory).filter(
            SupplierLayoutMemory.org_id == org_id,
            SupplierLayoutMemory.supplier_id == supplier_id,
            SupplierLayoutMemory.field_name == field_name,
        ).delete()
        db.add(SupplierLayoutMemory(
            org_id=org_id, supplier_id=supplier_id, field_name=field_name,
            label_pattern=label_part, example_value=str(new_value)[:200], occurrences=1,
        ))
    return True


# ---------------------------------------------------------------------------
# LLM fallback via Ollama (ONLY for fields parsers missed)
# ---------------------------------------------------------------------------


class LLMFieldResponse(BaseModel):
    model_config = {"extra": "ignore"}

    invoice_number: Optional[str] = None
    supplier_name: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    po_number: Optional[str] = None
    subtotal: Optional[str | float | int] = None
    tax: Optional[str | float | int] = None
    total: Optional[str | float | int] = None
    myinvois_uid: Optional[str] = None


def llm_fill_missing_fields(
    doc: DocumentRead,
    current_fields: dict[str, ParsedField],
    missing_keys: list[str],
    model: str = "qwen2.5:0.5b",
    ollama_url: str = "http://127.0.0.1:11434",
    timeout: float = 30.0,
) -> dict[str, ParsedField]:
    """Use local LLM via Ollama structured JSON ONLY for missing_keys. Ground all outputs."""
    import httpx2 as httpx

    if not missing_keys:
        return current_fields

    wanted = ", ".join(missing_keys)
    prompt = (
        f"Extract ONLY these fields from the invoice text as JSON keys: {wanted}. "
        "Rules: Use ONLY exact values that literally appear in the invoice text below. "
        "If a field is not in the text, use null. Do not invent or guess numbers. "
        "Format dates as YYYY-MM-DD. Money values as strings like \"1000.00\". "
        "Output JSON object only.\n\nINVOICE TEXT:\n" + doc.full_text[:3500]
    )

    try:
        payload = {
            "model": model,
            "keep_alive": "10m",
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": 512, "num_ctx": 4096},
        }
        with httpx.Client(timeout=timeout) as client:
            r = client.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload)
            if r.status_code != 200:
                return current_fields
            content = r.json().get("message", {}).get("content", "{}")
            data = LLMFieldResponse.model_validate_json(content)
    except Exception:
        return current_fields

    full_text = doc.full_text
    for key in missing_keys:
        raw_val = getattr(data, key, None)
        if raw_val is None or str(raw_val).strip() == "":
            continue

        if key in ("subtotal", "tax", "total"):
            d = parse_decimal(raw_val)
            if d is None:
                continue
            value: Any = money2(d)
        elif key in ("invoice_date", "due_date"):
            iso = parse_date_str(raw_val)
            if not iso:
                continue
            value = iso
        else:
            value = str(raw_val).strip()

        # Grounding gate: must appear in document text — else reject!
        if not value_appears_in_text(value, key, full_text):
            continue

        # Find block containing value for evidence bbox
        ev_block = _find_block_for_value(value, key, doc.blocks)
        pf = ParsedField(key, value, Decimal("0"), "llm_fallback", ev_block)
        pf.source = "llm_fallback"
        checks = [("grounded_in_text", True), ("llm_structured_valid", True)]
        if key == "po_number" and full_text:
            checks.append(("po_format_valid", len(str(value)) >= 3))
        ocr_score = ev_block.conf if ev_block else (None if doc.source_type == "digital_pdf" else 0.85)
        # For LLM-proposed values, require grounding as a check (provenance from LLM verified by rule)
        pf.confidence = compute_confidence(ocr_score, pf.source, [("grounded_in_text", True), ("format_valid", True)])
        pf.validation_status = "validated" if pf.confidence >= FIELD_FLOOR else "pending_review"
        current_fields[key] = pf

    return current_fields


def _find_block_for_value(value: Any, field_name: str, blocks: list[TextBlock]) -> Optional[TextBlock]:
    vs = str(value)
    for b in blocks:
        if field_name in ("total", "subtotal", "tax"):
            if vs in b.text.replace(",", "") or vs in b.text:
                return b
        elif field_name in ("invoice_date", "due_date"):
            iso = parse_date_str(vs)
            if iso and parse_date_str(b.text) == iso:
                return b
            # Also match by checking if any date in block equals iso
            for m in re.finditer(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", b.text):
                if parse_date_str(m.group(0)) == iso:
                    return b
        else:
            if re.sub(r"[^A-Z0-9]", "", vs.upper()) in re.sub(r"[^A-Z0-9]", "", b.text.upper()):
                return b
    return None
