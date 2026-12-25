"""Locale-aware pure Decimal money/number parsing (Stage 3 global tax engine).

Never uses floats. Handles:
  - 1,234.56 / 1 234.56 (standard thousands, dot decimal)
  - 1.234,56 / 69 623,40 / $ 889,20 (European dot-or-space thousands, comma decimal)
  - 60.000 in Indonesian context (dot thousands when style='european' or explicit idr/rp hint)
  - (100.00) accounting parentheses negative and leading/trailing minus signs.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

_CURRENCY_TOKENS = [
    "US$", "S$", "C$", "CA$", "A$", "NZ$", "MYR", "USD", "SGD", "EUR", "GBP", "IDR", "THB", "VND",
    "PHP", "INR", "AED", "SAR", "AUD", "NZD", "JPY", "CNY", "RMB", "SEK", "CZK", "UAH", "CAD",
    "RM", "Rp", "Kč", "kr", "kr.", "грн", "UAH", "₴", "€", "£", "₹", "₽", "₱", "฿", "₫", "¥", "元", "円",
    "Rs.", "Rs", "ر.س", "د.إ", "درهم", "﷼",
]
_CURRENCY_RE = re.compile(
    r"(?:" + "|".join(re.escape(t) for t in sorted(_CURRENCY_TOKENS, key=len, reverse=True)) + r")",
    re.IGNORECASE,
)
_NUM_TOKEN_RE = re.compile(
    r"\(?-?\s*(?:\d{1,3}(?:[.,'\u00a0 ]\d{3})+(?:[.,]\d{1,4})?|\d+(?:[.,]\d{1,6})?)\s*\)?|-?\d+(?:[.,]\d{1,6})?"
)


def parse_money_decimal(val: Any, style: str = "standard") -> Optional[Decimal]:
    """Parse a localized numeric string to Decimal (pure Decimal math)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, int):
        return Decimal(val)
    s = str(val).strip()
    if not s:
        return None

    s = s.replace("\u00a0", " ").replace("\u202f", " ").replace("'", "")
    neg = False
    if "(" in s and ")" in s and s.index("(") < s.index(")"):
        # Only treat parentheses as negative when around number or label like Total (100.00)
        m_paren = re.search(r"\(\s*-?[\d.,\s]+\s*\)", s)
        if m_paren:
            neg = True
            s = m_paren.group(0)[1:-1]

    s = _CURRENCY_RE.sub(" ", s)
    s = s.replace("%", " ")
    s = re.sub(r"\b(?:incl\.?|inc\.?|excl\.?)\b.*$", "", s, flags=re.I)
    # Remove any alphabetic residue (words like Total, Subtotal etc. if passed whole line fragment)
    # Strip leading text before first digit or sign
    m_first = re.search(r"[-+]?[\d]", s)
    if not m_first:
        return None
    s = s[m_first.start():]
    # Cut trailing text after last digit (keep closing parens handled above)
    m_last = list(re.finditer(r"\d", s))
    if not m_last:
        return None
    end = m_last[-1].end()
    tail = s[end:]
    if "-" in tail and not neg:
        neg = True
    s = s[:end]

    # Thousands spaces between digits (69 623,40 -> 69623,40)
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"(?<=\d)\s+(?=\d{3}\b)", "", s)

    if s.startswith("-"):
        neg = not neg if False else True
        s = s[1:].strip()
    s = s.replace("+", "").strip()

    has_comma = "," in s
    has_dot = "." in s

    if has_comma and has_dot:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_comma:
        if s.count(",") > 1:
            s = s.replace(",", "")
        else:
            after = s.split(",")[1]
            if len(after) == 3:
                # A single comma followed by exactly three digits is a thousands separator in
                # practice ("51,200", "Rp 60,000"); decimal commas carry 1-2 digits ("51,20").
                s = s.replace(",", "")
            else:
                s = s.replace(",", ".")
    elif has_dot:
        if s.count(".") > 1:
            s = s.replace(".", "")
        elif style == "european":
            integer_part, frac = s.split(".")
            if len(frac) == 3 and 1 <= len(integer_part.lstrip("0")) <= 3:
                s = integer_part + frac

    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def find_number_tokens(text: str, style: str = "standard") -> list[Decimal]:
    """Find numeric tokens in a line and convert with locale style."""
    if not text:
        return []
    t = text.replace("\u00a0", " ").replace("\u202f", " ")
    out = []
    for m in _NUM_TOKEN_RE.finditer(t):
        tok = m.group(0)
        d = parse_money_decimal(tok, style=style)
        if d is not None:
            out.append(d)
    return out


def money2(d: Decimal) -> Decimal:
    return Decimal(str(d)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# --- One rule for "is this document written 1.234,56 or 1,234.56?" -----------------------------
# Used by the table parser, the totals reader and the label fallback (each had its own regex).
_STRONG_EUROPEAN_HINT = re.compile(r"Rp\s*\d|\bIDR\b|\bCZK\b|Kč|грн", re.I)
_EU_AMOUNT = re.compile(r"\d{1,3}(?:\.\d{3})+,\d{2}\b|(?<![\d.,])\d+,\d{2}\b")
_STD_AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})+\.\d{2}\b|(?<![\d.,])\d+\.\d{2}\b")


def document_number_style(text: str) -> str:
    """'european' or 'standard' for a document (or a row) of text.

    Strong currency hints (Rp/IDR/CZK/Kč/грн) mean European grouping. Otherwise the more common
    amount format wins: "1.234,56" / "12,50" versus "1,234.56" / "12.50". A bare "EUR" is not a
    hint: English-language EUR invoices write 1,234.56, and treating them as European misreads them.
    """
    text = text or ""
    if _STRONG_EUROPEAN_HINT.search(text):
        return "european"
    return "european" if len(_EU_AMOUNT.findall(text)) > len(_STD_AMOUNT.findall(text)) else "standard"

