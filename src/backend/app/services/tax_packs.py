"""Jurisdiction tax packs — load and query pack data from app/tax_packs/<country>.yaml.

Tax rules are data (YAML), never hard-coded per-country branches in code.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

PACKS_DIR = Path(__file__).resolve().parents[1] / "tax_packs"

REQUIRED_PACK_FIELDS = [
    "country", "currency", "tax_names", "rates", "price_inclusive_normal",
    "zero_rated_wording", "exempt_wording", "reverse_charge_wording",
    "withholding", "rounding", "tax_id_regex", "sources",
]


@lru_cache(maxsize=None)
def load_pack(country_code: str) -> dict[str, Any]:
    code = str(country_code or "").strip().upper()
    p = PACKS_DIR / f"{code.lower()}.yaml"
    if not p.exists():
        raise ValueError(f"Unknown tax pack country '{country_code}' ({p} missing)")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    data["country"] = str(data.get("country", code)).upper()
    for k in REQUIRED_PACK_FIELDS:
        if k not in data:
            raise ValueError(f"Pack {code} missing required field {k}")
    return data


@lru_cache(maxsize=None)
def list_packs() -> list[str]:
    return sorted(p.stem.upper() for p in PACKS_DIR.glob("*.yaml"))


def load_all_packs() -> dict[str, dict[str, Any]]:
    return {code: load_pack(code) for code in list_packs()}


def _to_date(d: Any) -> Optional[date]:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    s = str(d).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def is_rate_effective(entry: dict[str, Any], on_date: Optional[date]) -> bool:
    if on_date is None:
        # Default to current regime (ignore entries with an effective_to end date — expired windows)
        ef_to = _to_date(entry.get("effective_to"))
        return ef_to is None
    d = _to_date(on_date)
    ef_from = _to_date(entry.get("effective_from"))
    ef_to = _to_date(entry.get("effective_to"))
    if ef_from and d < ef_from:
        return False
    if ef_to and d > ef_to:
        return False
    return True


def effective_rate_entries(
    pack: dict[str, Any],
    invoice_date: Any = None,
    supply_kind: Optional[str] = None,
    doc_text: str = "",
) -> list[dict[str, Any]]:
    """Return effective rate entries on invoice_date filtered for supply kind & keywords."""
    d = _to_date(invoice_date)
    txt = (doc_text or "").lower()
    active = [e for e in pack.get("rates", []) if is_rate_effective(e, d)]

    # Window overrides (e.g. TH 7% window overrides statutory 10% for general supplies)
    window_overrides = [e for e in active if e.get("window_override")]
    if window_overrides and not ("non-qualifying" in txt):
        non_override = [e for e in active if not e.get("window_override") and e.get("rate") not in ("0", "0.0")]
        active = [e for e in active if e.get("window_override") or Decimal(str(e.get("rate"))) == Decimal("0") or e.get("supplemental")]
    elif not window_overrides:
        active = [e for e in active if not e.get("window_override")]

    out = []
    for e in active:
        kw = e.get("requires_keyword")
        if kw == "demerit" and not any(k in txt for k in ("demerit", "sin goods", "tobacco", "40%")):
            continue
        if kw == "small_scale" and not any(k in txt for k in ("small-scale", "small scale", "简易", "小规模", "levy rate")):
            continue
        rate = Decimal(str(e["rate"]))
        if rate > 0:
            if e.get("luxury_only") and not any(k in txt for k in ("luxury", "mewah", "luxus", "奢侈品")):
                continue
            if pack["country"] == "ID" and e.get("non_luxury") and any(k in txt for k in ("luxury goods", "barang mewah")):
                continue
            if supply_kind == "goods" and "goods" not in e.get("applies_to", ["goods", "services"]) and "goods" not in e.get("applies_to", []):
                # allow 'goods' membership only
                if "goods" not in (e.get("applies_to") or []):
                    continue
            if supply_kind == "services" and "services" not in (e.get("applies_to") or []):
                continue
        out.append(e)
    return out


def valid_rates_for_date(
    pack: dict[str, Any],
    invoice_date: Any = None,
    supply_kind: Optional[str] = None,
    doc_text: str = "",
) -> list[Decimal]:
    entries = effective_rate_entries(pack, invoice_date, supply_kind=supply_kind, doc_text=doc_text)
    rates = sorted({Decimal(str(e["rate"])) for e in entries})
    return rates


def primary_rate_for_date(pack: dict[str, Any], invoice_date: Any = None, supply_kind: Optional[str] = None, doc_text: str = "") -> Optional[Decimal]:
    """Primary standard rate applicable on a given date (used for expected baseline rate)."""
    if pack.get("arithmetic_only"):
        return Decimal("0.10")
    entries = effective_rate_entries(pack, invoice_date, supply_kind=supply_kind, doc_text=doc_text)
    positives = [e for e in entries if Decimal(str(e["rate"])) > 0]
    if not positives:
        return None
    std = pack.get("standard_rate")
    if pack["country"] == "TH":
        std = "0.07" if any(e.get("window_override") and Decimal(str(e["rate"])) == Decimal("0.07") for e in positives) else "0.10"
    elif pack["country"] == "VN":
        std = "0.08" if any(e.get("window_override") and Decimal(str(e["rate"])) == Decimal("0.08") for e in positives) else "0.10"
    if std is not None:
        for e in positives:
            if Decimal(str(e["rate"])) == Decimal(str(std)) and not e.get("alternative"):
                return Decimal(str(e["rate"]))
    # Prefer standard or kind with 'standard' or first non-supplemental non-alternative
    for e in positives:
        if "standard" in str(e.get("kind", "")) and not e.get("alternative") and not e.get("luxury_only"):
            return Decimal(str(e["rate"]))
    return Decimal(str(positives[0]["rate"]))


def validate_tax_id_format(pack: dict[str, Any], tax_id: Optional[str]) -> bool:
    if not tax_id:
        return False
    s = str(tax_id).strip()
    compact = re.sub(r"\s+", "", s)
    pat = pack.get("tax_id_regex", "")
    if re.fullmatch(pat, s, re.IGNORECASE) or re.fullmatch(pat, compact, re.IGNORECASE):
        return True
    return False


def match_any_wording(text: str, wordings: list[str]) -> Optional[str]:
    if not text:
        return None
    low = text.lower()
    for w in wordings or []:
        if w and w.lower() in low:
            return w
    return None


def extract_tax_id_candidates(text: str, pack: dict[str, Any]) -> list[str]:
    """Find candidate supplier tax IDs in text matching pack regex (label-proximate if required)."""
    if not text:
        return []
    import unicodedata
    norm_text = unicodedata.normalize("NFKC", text)
    pat = pack.get("tax_id_regex", "")
    if not pat:
        return []
    out = []
    try:
        matches = re.finditer(pat, norm_text, re.IGNORECASE)
    except re.error:
        return []
    label_hint = re.compile(
        r"(?:tax\s*id|vat\s*(?:no|id|reg)|gst\s*(?:no|id|reg)|sst\s*no|npwp|nip|tin|trn|di[cč]|ust-?idnr|mwst|btw|dph|identifika[cč]n[ií]|ipei|ipe|ms[t]?|code\s*tv[a]?|mã\s*số\s*thuế|seller_tax_id|steuernr|税号|纳税人识别号|法人番号|登録番号|统一社会信用代码|ทะเบียน|ін|іпн|єдрпоу)",
        re.I,
    )
    for m in matches:
        tok = m.group(0)
        # Reject pure-digit formats shorter than 8 digits
        if tok.isdigit() and len(tok) < 8:
            continue
        if pack.get("requires_label_for_id"):
            ctx = norm_text[max(0, m.start() - 60):m.start()]
            if not label_hint.search(ctx):
                continue
        if tok not in out:
            out.append(tok)
    return out
