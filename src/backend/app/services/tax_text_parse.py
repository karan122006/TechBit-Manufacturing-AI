"""Multilingual text extraction of tax band/component lines, tax IDs, charges and withholding.

Pure text parsing + Decimal math (no DB, no OCR engine calls — works on text layer or OCR text).
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from typing import Any, Optional

from app.services.jurisdiction import normalize_script_text
from app.services.label_synonyms import LABEL_PATTERNS
from app.services.money_locale import find_number_tokens, parse_money_decimal

_LABEL_PATTERNS = [
    ("IGST", r"\bIGST\b", False),
    ("CGST", r"\bCGST\b", False),
    ("SGST", r"\bSGST\b|\bUTGST\b", False),
    ("GST", r"\bGST\b", False),
    ("QST", r"\bQST\b", False),
    ("PST", r"\bPST\b", False),
    ("HST", r"\bHST\b", False),
    ("SST", r"\bSST\b|Cukai\s+Jualan|Cukai\s+Perkhidmatan", False),
    ("Sales Tax", r"\bSales\s+Tax\b", False),
    ("Service Tax", r"\bService\s+Tax\b", False),
    ("VAT", r"\bVAT\b", False),
    ("TVA", r"\bTVA\b", False),
    ("BTW", r"\bBTW\b|Omzetbelasting", False),
    ("MwSt", r"\bMwSt\b|\bUSt\b|Umsatzsteuer|Mehrwertsteuer", False),
    ("DPH", r"\bDPH\b", False),
    ("Moms", r"\bMoms\b|Mervärdesskatt", False),
    ("PPN", r"\bPPN\b", False),
    ("ПДВ", r"ПДВ", False),
    ("增值税", r"增值税", False),
    ("消費税", r"消費税(?:等)?|\bConsumption\s+Tax\b", False),
    ("ภาษีมูลค่าเพิ่ม", r"ภาษีมูลค่าเพิ่ม", False),
    ("ضريبة القيمة المضافة", r"ضريبة\s*القيمة\s*المضافة|القيمة\s*المضافة", False),
]

_COMP_PATS = [(name, re.compile(p, re.I), is_sum) for name, p, is_sum in _LABEL_PATTERNS]

_TOTAL_TAX_LABEL_RE = re.compile(
    rf"(?:{LABEL_PATTERNS['total']}\s*(?:tax|vat|gst|sst|btw|tva|dph|mwst)|tax\s+total|gesamt\s*(?:mwst|ust)|total\s*de\s*tva|celkov[aá]\s*da[nň]|tổng\s*thuế)",
    re.I,
)

_TAX_ID_LABEL_RE = re.compile(
    rf"(?:{LABEL_PATTERNS['tax_id']}|USt-?IdNr|TIN\s*No|DI[CČ]|I[CČ]\s+DPH|EIN|"
    r"统一社会信用代码|纳税人识别号|法人番号|登録番号|MST|Mã\s*số\s*thuế|รหัสประจำตัวผู้เสียภาษี|ІПН|ЄДРПОУ)",
    re.I,
)

_FREIGHT_RE = re.compile(r"\b(?:freight|shipping|delivery\s*charge|carriage|fracht|frachtkosten|frais\s*de\s*port|transportkosten|po[sș]tage|biaya\s*kirim)\b", re.I)
_CHARGE_RE = re.compile(r"\b(?:handling\s*(?:fee|charge)?|other\s*charges?|insurance\s*fee|admin(?:istration)?\s*fee|packing\s*charge)\b", re.I)
_WHT_RE = re.compile(
    r"(?:withholding\s*(?:tax|vat)?|\bWHT\b|\bWVAT\b|\bEWT\b|\bCWT\b|PPh\s*(?:23|4)|GST\s*TDS|\bTDS\b|ภาษีหัก\s*ณ\s*ที่จ่าย|ضريبة\s*الاستقطاع)",
    re.I,
)

_EXPLICIT_INC_RE = re.compile(
    r"(?:prices?\s+(?:include|includes|including)\s+(?:vat|gst|tax|sst)|(?:vat|gst|sst)\s+inclusive|tax[-\s]inclusive|inclusive\s+of\s+(?:vat|gst|tax|sst)|"
    r"inklusive\s+(?:mwst|ust|mehrwertsteuer)|tva\s+comprise|toutes\s+taxes\s+comprises|brutto\s*inkl|税込|含增值税|含税|รวมภาษีมูลค่าเพิ่ม|harga\s+sudah\s+termasuk)",
    re.I,
)

CREDIT_NOTE_RE = re.compile(r"(?:credit\s*note|credit\s*memo|gutschrift|avoir|nota\s+kredit|คืนสินค้า|ใบลดหนี้|red-nota|紅字|退货|correction\s*note|nota\s*correzione)", re.I)


def detect_tax_currency_on_line(line: str) -> Optional[str]:
    m = re.search(r"\b(USD|EUR|MYR|SGD|GBP|IDR|THB|VND|PHP|INR|AED|SAR|AUD|NZD|JPY|CNY|RMB|SEK|CZK|UAH|CAD)\b", line, re.I)
    if m:
        return "CNY" if m.group(1).upper() == "RMB" else m.group(1).upper()
    if "€" in line:
        return "EUR"
    if "£" in line:
        return "GBP"
    if re.search(r"\bRM\s*[\d.]", line, re.I):
        return "MYR"
    if "$" in line:
        return "USD"
    return None


def extract_rate_from_line(tail: str) -> Optional[Decimal]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", tail)
    if not m:
        # reversed percent form e.g. '15 %' handled above; also '0.2' unlikely
        return None
    s = m.group(1).replace(",", ".")
    try:
        d = Decimal(s) / Decimal("100")
    except Exception:
        return None
    return d.quantize(Decimal("0.00001"))


def parse_tax_lines(text: str, pack: Optional[dict[str, Any]] = None, default_style: Optional[str] = None) -> list[dict[str, Any]]:
    """Extract tax band/component lines from text (deduplicated, skipping Subtotal/Total-Tax summary lines)."""
    if not text:
        return []
    style = default_style or (pack.get("decimal_style", "standard") if pack else "standard")
    if pack and pack.get("country") in ("DE", "FR", "NL", "SE", "CZ", "UA", "ID", "VN"):
        style = "european"
    norm = normalize_script_text(text)
    out = []
    seen = set()
    lines = [ln.strip() for ln in norm.splitlines() if ln.strip()]

    for ln in lines:
        low = ln.lower()
        if not ln:
            continue
        if re.match(r"^(?:sub\s*-?\s*total|subtotal|net\s*(?:amount|subtotal|total))\b", low, re.I):
            continue
        # Withholding tax lines (e.g. 'Withholding VAT 5%') are deducted from payable, NOT output VAT bands
        if _WHT_RE.search(ln):
            continue
        if any(k in low for k in ("tax invoice", "taxinvoice", "faktura vat")) and "%" not in ln:
            continue

        is_total_summary = bool(_TOTAL_TAX_LABEL_RE.search(ln))

        # Find first matching label in priority order (specific labels first: IGST/CGST/SGST before GST)
        matched_name = None
        m_lab = None
        for name, pat, _ in _COMP_PATS:
            mm = pat.search(ln)
            if mm:
                # Avoid matching bare 'Tax' inside 'Total Tax' handled via is_total_summary
                matched_name = name
                m_lab = mm
                break

        if matched_name is None:
            # Handle reversed Arabic segment tax label (e.g. '% 51' before Arabic label on reversed lines already included)
            continue

        # Tail after label; also check percent immediately BEFORE label ("20% VAT: ...")
        tail = ln[m_lab.end():]
        rate = extract_rate_from_line(tail)
        if rate is None and m_lab.start() > 0:
            pre = ln[:m_lab.start()]
            m_pre = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*$", pre.strip())
            if m_pre:
                rate = (Decimal(m_pre.group(1).replace(",", ".")) / Decimal("100")).quantize(Decimal("0.00001"))

        # If line only mentions label and has no rate and is not Total summary -> not a band (could be address/TIN line)
        if rate is None and not is_total_summary:
            continue

        # Remove percentages from amount part so '20%' never becomes amount 20
        amount_part = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", tail)
        # Strip inline base portion after ' on ' or ' base ' so base isn't mistaken for tax amount
        base_val = None
        m_base = re.search(r"\b(?:on\s+base|base|on)\b\s*[:=]?\s*([^\s,]+(?:[.,]\d+)?)\b", tail, re.I)
        if m_base:
            b_tok = re.findall(r"[\d.,]+", m_base.group(0))
            if b_tok:
                base_token = b_tok[-1]
                # Many English-language PDFs use comma thousands separators
                # even when the jurisdiction's normal locale is European.
                base_style = "standard" if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+\.\d+", base_token) else style
                base_val = parse_money_decimal(base_token, style=base_style)
            amount_part = re.sub(r"\b(?:on\s+base|base|on)\b\s*[:=]?\s*[^\s]+(?:\s+\d+(?:[.,]\d+)?)?", " ", amount_part, count=1, flags=re.I)

        # Prefer amount after colon if colon present in tail
        if ":" in amount_part:
            after_colon = amount_part.split(":")[-1]
            nums = find_number_tokens(after_colon, style=style)
        else:
            nums = find_number_tokens(amount_part, style=style)
        tax_amt = nums[0] if nums else None

        # For explicit tax-inclusive gross lines with label 'incl.' skip
        if tax_amt is not None and tax_amt == Decimal("0") and rate is not None and rate > 0 and not is_total_summary:
            # keep tax_amt = 0 -> genuine wrong tax 0 on positive rate band!
            pass

        tc = detect_tax_currency_on_line(ln)
        key = (matched_name, str(rate), str(tax_amt), is_total_summary)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "label": matched_name, "rate": str(rate) if rate is not None else None,
            "tax": str(tax_amt) if tax_amt is not None else None,
            "base": str(base_val) if base_val is not None else None,
            "tax_currency": tc, "is_total_summary": is_total_summary, "line": ln[:200],
        })

    return out


def parse_global_money_fallback(fields: dict, doc) -> dict:
    """Fill missing core money/date/number fields on any language layout using global label & locale parsers.

    Never overwrites fields already extracted by legacy parser (keeps Stage 2 outputs identical).
    Only fills a field when its value can be grounded in the document text.
    """
    from app.services.field_parser import ParsedField, parse_date_str
    from app.services.money_locale import parse_money_decimal

    src_label = "pdf_text" if doc.source_type == "digital_pdf" else "ocr"
    blocks_all = list(doc.blocks) + list(doc.rows)
    style = "european" if re.search(r"(?:Rp\s*\d|\bIDR\b|\bCZK\b|Kč|\bEUR\b.*\d+,\d{2})", "\n".join(b.text for b in blocks_all[:40]), re.I) else "standard"

    def find_num_label(patterns: list[str]) -> Optional[tuple]:
        for b in blocks_all:
            for pat in patterns:
                m = re.search(pat, b.text, re.I)
                if not m:
                    continue
                tail = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", b.text[m.end():])
                # Cut at next label on same line
                tail = re.split(r"\s+(?:Subtotal|Total|VAT|GST|TVA|BTW|DPH|PPN|Moms|SST|MwSt|USt|DPH)\b", tail, flags=re.I)[0]
                nums = []
                for tok_m in re.finditer(r"-?\(?\d[\d\s.,]*\)?", tail):
                    d = parse_money_decimal(tok_m.group(0), style=style)
                    if d is not None:
                        nums.append(d)
                if nums:
                    return nums[0], b
        return None

    if "subtotal" not in fields:
        r = find_num_label([
            r"(?:sub\s*-?\s*total|net\s*subtotal|subtotaal|sous-total|total\s*HT|nettobetrag|nettosumme)",
            r"(?:základ\s+daně|сумма\s+без\s+пдв|не\s*пдв|без\s*пдв|金額|税抜|税前|المجموع\s*الفرعي)",
        ])
        if r:
            fields["subtotal"] = ParsedField("subtotal", money2_q(r[0], style), Decimal("0"), src_label, r[1])

    if "tax" not in fields:
        # Multilingual tax lines via band parser (exclude Subtotal lines already skipped there)
        from app.services.tax_text_parse import parse_tax_lines
        cand = parse_tax_lines("\n".join(b.text for b in blocks_all), pack=None, default_style=style)
        # Prefer non-total summary band or total summary with explicit tax label
        non_sum = [c for c in cand if not c["is_total_summary"] and c["tax"] is not None and not c["label"] in ("GST",) and re.search(r"(?:^|\s)(?:tax|vat|sst|tva|btw|dph|moms|ppn|mwst|ust|gst)\b", c["line"], re.I)]
        pick = non_sum[0] if non_sum else next((c for c in cand if c["tax"] is not None and not re.search(r"sub\s*-?\s*total", c["line"], re.I)), None)
        if pick is not None:
            # Locate block containing label & amount
            b_ev = next((b for b in blocks_all if pick["label"] in b.text or pick["line"][:20] in b.text), blocks_all[0] if blocks_all else None)
            fields["tax"] = ParsedField("tax", money2_q(Decimal(str(pick["tax"])), style), Decimal("0"), src_label, b_ev)

    if "total" not in fields:
        r = find_num_label([
            r"(?:grand\s*total|total\s*(?:ttc|brutto|betrag|amount|payable|price|sst)|amount\s*due|net\s*à\s*payer|net\s*a\s*payer|"
            r"rechnungsbetrag|gesamtbetrag|endbetrag|bruttosumme|celkem\s*k\s*úhradě|celkem|att\s*betala|summa\s*att\s*betala|"
            r"всього|усього|разом|загальна\s*сума|价税合计|合计|総合計|請求金額|合計|รวมทั้งสิ้น|ยอดรวมทั้งสิ้น|الإجمالي|المجموع)",
        ])
        if r:
            fields["total"] = ParsedField("total", money2_q(r[0], style), Decimal("0"), src_label, r[1])

    # Dates fallback for localized labels
    date_pat = r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}"
    if "invoice_date" not in fields:
        for b in blocks_all[:40]:
            m = re.search(r"(?:datum\s*vystavení|datum\s*faktury|factuurdatum|fakturadatum|datum\s*de\s*factur|date\s*d['e]\s*émission|开票日期|วันที่|дата\s*виставлення|дата\s*рахунку|rechnungsdatum|issue\s*date|invoice\s*date)" + r"[^\d]{0,8}" + f"({date_pat})", b.text, re.I)
            if m:
                iso = parse_date_str_global(m.group(1))
                if iso:
                    fields["invoice_date"] = ParsedField("invoice_date", iso, Decimal("0"), src_label, b)
                    break
    if "due_date" not in fields:
        for b in blocks_all[:40]:
            m = re.search(r"(?:datum\s*splatnosti|splatnost|vervaldatum|förfallodatum|fälligkeitsdatum|date\s*d['e]\s*échéance|due\s*date|payment\s*due|支付期限|期限日|сплатити\s*до)" + r"[^\d]{0,8}" + f"({date_pat})", b.text, re.I)
            if m:
                iso = parse_date_str_global(m.group(1))
                if iso:
                    fields["due_date"] = ParsedField("due_date", iso, Decimal("0"), src_label, b)
                    break

    # Invoice number fallback (Czech Faktura / German Rechnung / No. / French N°)
    if "invoice_number" not in fields:
        for b in blocks_all[:30]:
            m = re.search(r"(?:faktura|rechnung(?:snummer)?|facture|n°|invoice)\s*(?:no\.?|č\.?|číslo|nummer)?\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/\.]{2,20})", b.text, re.I)
            if m:
                tok = m.group(1).strip(".-")
                if re.search(r"\d", tok) and tok.lower() not in ("faktura", "invoice"):
                    fields["invoice_number"] = ParsedField("invoice_number", tok, Decimal("0"), src_label, b)
                    break
    return fields


def money2_q(d, style="standard"):
    from app.services.field_parser import money2
    # For 0-decimal currencies style eur on CORD still quantize to 2 decimals money2 — numeric equality handles
    return money2(d)


def parse_date_str_global(s: str) -> Optional[str]:
    from datetime import date
    s = s.strip().rstrip(".,;")
    m = re.match(r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{2,4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            try:
                return date(y, d, mo).isoformat()
            except ValueError:
                return None
    from app.services.field_parser import parse_date_str
    return parse_date_str(s)


def parse_labelled_tax_id(text: str) -> Optional[str]:
    """Extract an explicitly labelled supplier tax ID token from text."""
    if not text:
        return None
    norm = normalize_script_text(text)
    for ln in norm.splitlines():
        if any(k in ln.lower() for k in ("buyer tax", "customer tax", "client tax", "buyer tin", "customer tin")):
            continue
        m = _TAX_ID_LABEL_RE.search(ln)
        if not m:
            continue
        tail = ln[m.end():].strip(" :#=\t-")
        if not tail:
            continue
        # Stop tail at next known label keyword on same line
        tail = re.split(r"\s{2,}|\s+(?:Address|Date|Due|Invoice|Phone|Tel|Email)\b", tail, maxsplit=1, flags=re.I)[0].strip()
        m_tok = re.match(r"([A-Za-z0-9][A-Za-z0-9\-\./]{6,24})", re.sub(r"\s+", " ", tail).replace(" ", "") if re.match(r"^(?:DE|FR|NL|SE|CZ|GB|CZ|IE|ES|IT|PL)\s*\d", tail, re.I) else tail)
        if not m_tok:
            continue
        tok = m_tok.group(1).rstrip(".-")
        if tok.isalpha():
            continue
        return tok
    return None


def parse_amounts_by_labels(text: str, regex: re.Pattern, style: str = "standard") -> list[dict[str, Any]]:
    out = []
    for ln in (text or "").splitlines():
        m = regex.search(ln)
        if not m:
            continue
        if "total" in ln.lower() and not regex.pattern.startswith(r"(?:Withholding") and regex is _WHT_RE:
            continue
        tail = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", ln[m.end():])
        nums = find_number_tokens(tail, style=style)
        rate_m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", ln[m.end():])
        if nums:
            out.append({"amount": nums[0], "rate": rate_m.group(1) if rate_m else None, "line": ln.strip()[:200]})
    return out


def extract_global_printed_rate(text: str) -> Optional[Decimal]:
    """Extract printed percentage tax rate from multilingual label patterns (fraction Decimal)."""
    if not text:
        return None
    norm = normalize_script_text(text)
    # Specific labels in priority order (SST, CGST etc. before generic VAT/tax)
    pats = [
        r"(?:sst|service\s*tax|sales\s*tax|gst)\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"(\d+(?:\.\d+)?)\s*%\s*(?:sst|service\s*tax|sales\s*tax|gst)\b",
        r"(?:cgst|sgst|igst)\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"\bvat\b\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"(\d+(?:\.\d+)?)\s*%\s*\bvat\b",
        r"\btva\b\s*\(?\s*(\d+(?:[.,]\d+)?)\s*%",
        r"\bbtw\b\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"(?:mwst|umsatzsteuer|mehrwertsteuer)\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"\bdph\b\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"\bmoms\b\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"\bppn\b\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"пдв\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"增值税\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"消費税(?:等)?\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"ภาษีมูลค่าเพิ่ม\s*\(?\s*(\d+(?:\.\d+)?)\s*%",
        r"(?:ضريبة\s*القيمة\s*المضافة|القيمة\s*المضافة)\D{0,20}?(\d+(?:\.\d+)?)\s*%",
        r"(\d+(?:\.\d+)?)\s*%\s*(?:ضريبة\s*القيمة\s*المضافة|القيمة\s*المضافة)",
    ]
    for p in pats:
        m = re.search(p, norm, re.I)
        if m:
            val = m.group(1).replace(",", ".")
            return (Decimal(val) / Decimal("100")).quantize(Decimal("0.00001"))
    return None


def is_explicit_tax_inclusive(text: str) -> bool:
    return bool(_EXPLICIT_INC_RE.search(normalize_script_text(text or "")))


def is_credit_note_text(text: str) -> bool:
    return bool(CREDIT_NOTE_RE.search(normalize_script_text(text or "")))
