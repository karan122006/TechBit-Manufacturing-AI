"""Language-independent invoice summary and registration-label vocabulary."""
from __future__ import annotations

import re

LABEL_SYNONYMS = {
    "subtotal": (
        "subtotal", "sub-total", "taxable value", "taxable amount",
        "net amount", "net total", "total excl vat", "total ex vat",
        "total excluding vat", "nettobetrag", "zwischensumme",
        "sous-total", "total ht", "base taxable", "subtotal neto",
        "importe neto", "imponibile", "subtotale", "nettotaal",
        "小計", "小计", "税抜合計", "合計（税抜）", "합계(세전)",
    ),
    "tax": (
        "tax", "vat", "gst", "sales tax", "service tax", "sst", "tva",
        "mwst", "ust", "umsatzsteuer", "mehrwertsteuer", "btw", "dph",
        "moms", "ppn", "igv", "iva", "imposto", "消費税", "增值税",
        "增值稅", "ภาษีมูลค่าเพิ่ม", "thuế gtgt", "pajak", "세금",
        "ضريبة القيمة المضافة",
    ),
    "total": (
        "total", "grand total", "total payable", "amount due",
        "amount payable", "total amount", "net total", "total incl vat",
        "total including vat", "gesamtbetrag", "gesamtsumme", "endbetrag",
        "total à payer", "total a payer", "total ttc", "importe total",
        "totale", "totaal", "valor total", "小計含税", "合計", "합계",
        "应付合计", "合計金額",
        # Czech / Slovak, also as OCR prints them without diacritics or with letters dropped
        "celkem k úhradě", "celkem k uhrade", "celkem k úhrad", "k úhradě", "k uhrade",
        "k zaplacení", "k zaplaceni", "celková částka", "celkova castka", "celková ástka",
        "celkova astka", "celková suma", "suma k úhrade", "spolu k úhrade",
    ),
    "tax_id": (
        "tax id", "tax identification", "tax number", "vat reg no",
        "vat registration no", "vat no", "vat id", "gstin", "gst reg no",
        "gst registration no", "gst no", "trn", "abn", "sst no", "tin",
        "npwp", "ust-idnr", "ust id", "mwst nr", "btw nr", "nif", "cif",
        "ruc", "ein", "统一社会信用代码", "纳税人识别号", "法人番号",
        "登録番号", "mã số thuế", "เลขประจำตัวผู้เสียภาษี",
        "رقم التسجيل الضريبي", "رقم ضريبة القيمة المضافة",
    ),
}


def _pattern(phrase: str) -> str:
    escaped = re.escape(phrase).replace(r"\ ", r"\s+")
    return rf"(?<![A-Za-z]){escaped}(?![A-Za-z])" if re.search(r"[A-Za-z]", phrase) else escaped


LABEL_PATTERNS = {
    kind: "(?:" + "|".join(_pattern(v) for v in values) + ")"
    for kind, values in LABEL_SYNONYMS.items()
}


def label_regex(kind: str) -> re.Pattern[str]:
    return re.compile(LABEL_PATTERNS[kind], re.IGNORECASE)


def contains_label(text: str, kind: str) -> bool:
    return bool(label_regex(kind).search(text or ""))


# --- Identifier labels -------------------------------------------------------------------------
# A row carrying one of these labels holds an identifier (tax/VAT/company number), never an amount.
# Parsers must not read money from such a row ("USt-IdNr DE987654321" is not tax 987,654,321).
TAX_ID_LABEL_RE = re.compile(
    rf"(?:{LABEL_PATTERNS['tax_id']}|USt-?IdNr|TIN\s*No|DI[CČ]|I[CČ]\s+DPH|EIN|"
    r"统一社会信用代码|纳税人识别号|法人番号|登録番号|MST|Mã\s*số\s*thuế|รหัสประจำตัวผู้เสียภาษี|ІПН|ЄДРПОУ)",
    re.I,
)

# Company / registration numbers that are not tax IDs.
OTHER_ID_LABEL_RE = re.compile(
    r"N[°ºo]\.?\s*(?:de\s*)?TVA|TVA\s*intra|BTW-?(?:nummer|nr)|registration\s*(?:no|number)|reg\.?\s*no|\bABN\b|\bACN\b|\bUEN\b|\bCIF\b|\bNIF\b",
    re.I,
)


def is_identifier_label(text: str) -> bool:
    """True when ``text`` contains a tax-ID or registration-number label."""
    return bool(TAX_ID_LABEL_RE.search(text or "") or OTHER_ID_LABEL_RE.search(text or ""))
