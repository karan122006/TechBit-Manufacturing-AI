"""Jurisdiction detection from tax ID format, currency, tax label text, and address.

Pure deterministic scoring (no ML, never auto-corrects values).
Returns detected country, confidence score (Decimal), and evidence list used.
Confidence >= HIGH_CONFIDENCE_THRESHOLD (0.50) with clear margin counts as high confidence.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.services.tax_packs import list_packs, load_pack
from app.services.label_synonyms import LABEL_PATTERNS

HIGH_CONFIDENCE_THRESHOLD = Decimal("0.50")
MIN_MARGIN = Decimal("0.08")


def normalize_script_text(text: str) -> str:
    """NFKC normalize (un-shapes Arabic presentation forms) and add reversed Arabic segments fallback."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)
    # RapidOCR logical Arabic recognizer returns visual-order segments; build a companion text with
    # each Arabic segment reversed so label checks work on either orientation.
    extra_lines = []
    for seg in norm.split("\n"):
        if re.search(r"[\u0600-\u06FF]", seg):
            # Reverse only runs of Arabic characters & spaces (keep numbers/Latin orientation readable)
            rev = re.sub(
                r"[\u0600-\u06FF\u200e\u200f\s]+",
                lambda m: m.group(0)[::-1],
                seg,
            )
            extra_lines.append(rev)
    if extra_lines:
        return norm + "\n" + "\n".join(extra_lines)
    return norm


_CURRENCY_CODE_MAP = {
    "MYR": ["MY"], "SGD": ["SG"], "IDR": ["ID"], "THB": ["TH"], "VND": ["VN"], "PHP": ["PH"],
    "INR": ["IN"], "AED": ["AE"], "SAR": ["SA"], "AUD": ["AU"], "NZD": ["NZ"], "JPY": ["JP"],
    "CNY": ["CN", "JP"], "RMB": ["CN"], "GBP": ["GB"], "SEK": ["SE"], "CZK": ["CZ"], "UAH": ["UA"],
    "CAD": ["CA"], "EUR": ["DE", "FR", "NL"], "USD": ["US"], "MYR ": ["MY"],
}


def detect_currency_code(text: str, explicit_currency: Optional[str] = None) -> Optional[str]:
    if explicit_currency:
        return str(explicit_currency).strip().upper()
    t = unicodedata.normalize("NFKC", text or "")
    # Prefer ISO 4217 codes appearing as standalone tokens
    m = re.findall(r"\b(MYR|SGD|IDR|THB|VND|PHP|INR|AED|SAR|AUD|NZD|JPY|CNY|RMB|GBP|SEK|CZK|UAH|CAD|EUR|USD)\b", t, re.I)
    if m:
        code = m[0].upper()
        return "CNY" if code == "RMB" else code
    # Symbols / local prefixes
    if re.search(r"\bRM\s*[\d.]", t, re.I):
        return "MYR"
    if re.search(r"\bRp\.?\s*[\d.]", t, re.I):
        return "IDR"
    if "฿" in t or "บาท" in t:
        return "THB"
    if "₱" in t or re.search(r"\bPHP\s*[\d.]", t, re.I):
        return "PHP"
    if "₹" in t:
        return "INR"
    if "₫" in t or re.search(r"\d\s*đ\b", t):
        return "VND"
    if "грн" in t.lower() or "₴" in t:
        return "UAH"
    if "kč" in t.lower():
        return "CZK"
    if "kr" in t.lower() and re.search(r"\d\s*kr\b", t.lower()):
        return "SEK"
    if "€" in t:
        return "EUR"
    if "£" in t:
        return "GBP"
    if "¥" in t or "円" in t:
        return "JPY"
    if "$" in t:
        return "USD"
    return None


_LABEL_WEIGHTS = [
    # (regex pattern, country or None, base_weight, note)
    (r"\bCGST\b|\bSGST\b|\bIGST\b", "IN", "0.40", "Indian split GST label (CGST/SGST/IGST)"),
    (r"\bGSTIN\b", "IN", "0.40", "GSTIN label"),
    (r"\bGST\s*(?:Reg(?:istration)?\s*)?(?:No|Number|ID)\b", "SG", "0.35", "Singapore GST registration label"),
    (r"\bABN\b", "AU", "0.35", "Australian Business Number label"),
    (r"\bSST\b", "MY", "0.32", "SST label"),
    (r"\bCukai\s+(?:Jualan|Perkhidmatan)\b", "MY", "0.35", "Malay SST label"),
    (r"\bMwSt\b|\bUSt\b|Umsatzsteuer|Mehrwertsteuer", "DE", "0.38", "German VAT label (MwSt/USt/Umsatzsteuer)"),
    (r"\bTVA\b", "FR", "0.38", "French TVA label"),
    (r"\bBTW\b|Omzetbelasting", "NL", "0.38", "Dutch BTW label"),
    (r"\bMoms\b|Mervärdesskatt", "SE", "0.38", "Swedish Moms label"),
    (r"\bDPH\b|Daň\s+z\s+přidané\s+hodnoty", "CZ", "0.38", "Czech DPH label"),
    (r"ПДВ", "UA", "0.40", "Ukrainian ПДВ label"),
    (r"增值税", "CN", "0.40", "Chinese 增值税 label"),
    (r"消費税|消費税等", "JP", "0.40", "Japanese 消費税 label"),
    (r"ภาษีมูลค่าเพิ่ม", "TH", "0.40", "Thai ภาษีมูลค่าเพิ่ม label"),
    (r"ضريبة\s*القيمة\s*المضافة|القيمة\s*المضافة", "AE", "0.25", "Arabic VAT label (shared AE/SA)"),
    (r"ضريبة\s*القيمة\s*المضافة|القيمة\s*المضافة", "SA", "0.25", "Arabic VAT label (shared AE/SA)"),
    (r"\bPPN\b|Pajak\s+Pertambahan\s+Nilai", "ID", "0.36", "Indonesian PPN label"),
    (r"\bSales\s+Tax\b", "US", "0.22", "Sales Tax label (US common; also MY historical context)"),
    (r"\bSales\s+Tax\b", "MY", "0.06", "Sales tax wording"),
    (r"\bQST\b", "CA", "0.32", "Quebec QST label"),
    (r"\bHST\b", "CA", "0.25", "Canadian HST label"),
    (r"\bGST\b", None, "0.09", "GST label (shared across GST jurisdictions)"),
    (r"\bVAT\b", None, "0.06", "VAT label (shared international VAT wording)"),
]

_VAT_LABEL_COUNTRIES = {p["country"] for p in [load_pack(c) for c in list_packs()] if any(lbl.lower() == "vat" for lbl in p.get("tax_labels", []))}


def detect_jurisdiction(
    text: str,
    currency: Optional[str] = None,
    tax_id: Optional[str] = None,
    invoice_date: Any = None,
) -> dict[str, Any]:
    """Detect jurisdiction with confidence score and evidence list."""
    norm = normalize_script_text(text or "")
    compact_no_ws = re.sub(r"\s+", "", norm)
    scores: dict[str, Decimal] = {code: Decimal("0") for code in list_packs()}
    evidence: list[dict[str, Any]] = []
    packs = {code: load_pack(code) for code in list_packs()}

    # 1. Tax ID format channel
    id_label_re = re.compile(
        rf"(?:{LABEL_PATTERNS['tax_id']}|tax\s*id|vat|gst|sst|npwp|nip|tin|trn|"
        r"di[cč]|dic|ust|mwst|btw|dph|пдв|іпн|єдрпоу|инн|税|发票|mst|"
        r"thuế|code|number|no\.?|번호|เลข)",
        re.I,
    )
    id_hit_countries: set[str] = set()

    def _score_tax_id_candidate(candidate: str, ctx: str, origin: str):
        c_compact = re.sub(r"\s+", "", candidate)
        if len(c_compact) < 8:
            return
        for code, pack in packs.items():
            if pack.get("arithmetic_only") and not pack.get("detector_tax_id_regex"):
                continue
            pat = pack.get("detector_tax_id_regex") or pack.get("tax_id_regex") or ""
            try:
                m = re.fullmatch(pat, c_compact, re.I)
            except re.error:
                m = None
            if not m:
                continue
            if pack.get("requires_label_for_id") and origin != "explicit_tax_id":
                if not id_label_re.search(ctx):
                    continue
            has_alpha = bool(re.search(r"[A-Za-z]", c_compact))
            labelled = bool(id_label_re.search(ctx))
            w = Decimal("0.45") if has_alpha or labelled else Decimal("0.18")
            if code in id_hit_countries and origin != "explicit_tax_id":
                continue
            id_hit_countries.add(code)
            ev = {
                "type": "tax_id_format", "country": code, "value": candidate[:60],
                "weight": str(w), "detail": f"Tax ID '{candidate[:40]}' matches {code} format pattern",
            }
            # Store max weight per country for this channel
            chan_key = f"_id_w_{code}"
            prev = scores.setdefault(chan_key, Decimal("0"))
            if w > prev:
                scores[chan_key] = w
                scores[code] += (w - prev)
                evidence.append(ev)

    if tax_id:
        _score_tax_id_candidate(str(tax_id), "tax id: ", "explicit_tax_id")
    for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9\-\.]{7,24}", norm):
        tok = m.group(0)
        if tok.isdigit() and len(tok) < 9:
            continue
        ctx = norm[max(0, m.start() - 45):m.start()]
        _score_tax_id_candidate(tok, ctx, "text_scan")
    # Also bounded direct scan for country-prefixed alphanumeric tax ID formats (handles adjacent punctuation/labels)
    for code, pack in packs.items():
        pat = pack.get("tax_id_regex") or ""
        if not re.search(r"[A-Za-z]", pat.replace("\\d", "")):
            continue
        try:
            for mm in re.finditer(r"(?<![A-Za-z0-9])" + pat + r"(?![A-Za-z0-9])", norm, re.I):
                ctx = norm[max(0, mm.start() - 45):mm.start()]
                if pack.get("requires_label_for_id") and not id_label_re.search(ctx):
                    continue
                _score_tax_id_candidate(mm.group(0), ctx, "text_scan")
        except re.error:
            continue

    # Registration numbers are often grouped for readability
    # ("GB 123 4567 89"). Validate the compact form but retain the original
    # spaced value in evidence.
    spaced_id_re = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Za-z]{0,3}[\s-]*)?\d(?:[\d\s-]{7,24})\d(?![A-Za-z0-9])"
    )
    for line in norm.splitlines():
        label_match = id_label_re.search(line)
        if not label_match:
            continue
        tail = line[label_match.end():]
        for match in spaced_id_re.finditer(tail):
            candidate = match.group(0).strip()
            _score_tax_id_candidate(candidate, line, "explicit_tax_id")

    # 2. Currency channel
    cur_code = detect_currency_code(norm, explicit_currency=currency)
    cur_map = _CURRENCY_CODE_MAP.get(cur_code or "", [])
    for code in cur_map:
        if code not in scores:
            continue
        if cur_code == "EUR":
            w = Decimal("0.06")
        elif cur_code == "USD":
            w = Decimal("0.22") if re.search(r"\bUSD\b", norm) else Decimal("0.08")
        elif cur_code == "CNY" and code == "JP":
            w = Decimal("0.05")
        elif cur_code in ("USD", "EUR") and code not in cur_map:
            w = Decimal("0.04")
        else:
            w = Decimal("0.25")
        if w > scores.get(f"_cur_w_{code}", Decimal("0")):
            scores[f"_cur_w_{code}"] = w
            scores[code] += w
            evidence.append({"type": "currency", "country": code, "value": cur_code, "weight": str(w), "detail": f"Currency {cur_code}"})

    # 3. Tax label channel
    matched_label_keys: set[str] = set()
    for pat, target, w_s, desc in _LABEL_WEIGHTS:
        m = re.search(pat, norm, re.I)
        if not m:
            continue
        w = Decimal(w_s)
        targets = list_packs() if target is None and "GST" in pat else ([target] if target else [])
        if target is None and "VAT" in pat:
            targets = [c for c in _VAT_LABEL_COUNTRIES if c in scores]
        for code in targets:
            k = f"_lbl_{code}_{'vat' if target is None and 'VAT' in pat else ('gst' if target is None else target)}"
            if k in matched_label_keys:
                continue
            matched_label_keys.add(k)
            prev_key = f"_lbl_max_{code}_{'shared' if target is None else 'spec'}"
            prev = scores.get(prev_key, Decimal("0"))
            if w > prev:
                scores[prev_key] = w
                scores[code] += (w - prev)
                evidence.append({"type": "tax_label", "country": code, "value": m.group(0), "weight": str(w), "detail": desc})

    # 4. Address & corporate markers channel
    for code, pack in packs.items():
        addr_hits = []
        for kw in pack.get("address_keywords", []):
            if not kw:
                continue
            if re.search(r"[^\x00-\x7f]", kw):
                if kw.lower() in norm.lower():
                    addr_hits.append(kw)
            elif len(kw.strip()) <= 3:
                if re.search(r"(?<![A-Za-z])" + re.escape(kw.strip()) + r"(?![A-Za-z])", norm, re.I):
                    addr_hits.append(kw.strip())
            else:
                if re.search(r"(?<![A-Za-z])" + re.escape(kw.strip()) + r"(?![A-Za-z])", norm, re.I):
                    addr_hits.append(kw.strip())
        if addr_hits:
            w = Decimal("0.25")
            scores[f"_addr_w_{code}"] = w
            scores[code] += w
            evidence.append({"type": "address", "country": code, "value": addr_hits[0], "weight": str(w), "detail": f"Address keyword '{addr_hits[0]}'"})
        corp_hits = [c for c in pack.get("corporate_markers", []) if c.lower() in norm.lower()]
        if corp_hits:
            w = Decimal("0.30")
            scores[f"_corp_w_{code}"] = w
            scores[code] += w
            evidence.append({"type": "corporate_marker", "country": code, "value": corp_hits[0], "weight": str(w), "detail": f"Company suffix '{corp_hits[0]}'"})

    # Clean internal tracking keys from scores map
    clean_scores = {k: v.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP) for k, v in scores.items() if not k.startswith("_")}

    ranked = sorted(clean_scores.items(), key=lambda kv: (-kv[1], kv[0]))
    top_code, top_score = ranked[0] if ranked else (None, Decimal("0"))
    second_score = ranked[1][1] if len(ranked) > 1 else Decimal("0")

    margin = top_score - second_score
    confident = top_score >= HIGH_CONFIDENCE_THRESHOLD and margin >= MIN_MARGIN
    detected_country = top_code if confident else None

    # Confidence reported in [0, 0.99]; is_high_confidence reflects threshold + margin rules
    conf = min(Decimal("0.99"), top_score) if top_score > 0 else Decimal("0")
    country_evidence = [e for e in evidence if e.get("country") == top_code] if top_code else []

    return {
        "country": detected_country,
        "top_candidate": top_code,
        "confidence": str(conf),
        "confidence_decimal": conf,
        "is_high_confidence": confident,
        "threshold": str(HIGH_CONFIDENCE_THRESHOLD),
        "margin": str(margin),
        "second_candidate": ranked[1][0] if len(ranked) > 1 else None,
        "second_score": str(second_score),
        "evidence": country_evidence,
        "all_evidence": evidence,
        "scores_by_country": {k: str(v) for k, v in clean_scores.items() if v > 0},
        "currency_detected": cur_code,
    }
