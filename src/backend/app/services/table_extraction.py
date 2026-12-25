"""Global table & line-item extraction keeping ALL columns (SKU, HS code, discount %, tax rate, UOM, batch).

Pure Decimal math. Used alongside legacy parse_line_items (never replaces legacy Stage 2 results).
"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.services.document_blocks import DocumentRead, TextBlock
from app.services.money_locale import parse_money_decimal

_COL_ROLES = [
    ("hs_code", re.compile(r"(?:hs\s*code|hs\b|hts|commodity\s*code|kód\s*hs|海关编码|hs编码)", re.I)),
    ("sku", re.compile(r"(?:sku|item\s*code|part\s*no|product\s*code|art(?:ikel)?[-.\s]*nr|artikel|kód|item\s*no|物料编码|货号)", re.I)),
    ("description", re.compile(r"(?:description|item|particulars|product|name|desc|bezeichnung|popis|název|название|опис|品名|商品名称|รายการ|وصف|指定)", re.I)),
    ("batch", re.compile(r"(?:batch|lot|charge|šarže|批次|批号|партія)", re.I)),
    ("qty", re.compile(r"(?:^|\s)(qty|quantity|menge|množství|количество|数量|จำนวน)(?:$|\s)", re.I)),
    ("uom", re.compile(r"(?:^|\s)(uom|unit\s*of\s*measure|mj|jednotka|einheit|ед\.?\s*изм|単位|单位)(?:$|\s)", re.I)),
    ("discount_pct", re.compile(r"(?:discount|disc\.?|rabatt|sleva|zľava|скидка|割引|折扣)", re.I)),
    ("tax_rate", re.compile(r"(?:tax\s*(?:rate|%|%)|vat\s*%|sst\s*%|gst\s*%|mwst\s*%|dph\s*%|ст\.?\s*пдв|税率|税率%|vatsaz)", re.I)),
    ("unit_price", re.compile(r"(?:unit\s*price|price|preis|cena|jedn\.?\s*cena|ціна|単価|单价|ราคาต่อหน่วย)", re.I)),
    ("amount", re.compile(r"(?:amount|line\s*total|net\s*amount|betrag|summe|částka|сумма|сума|金額|金額|จำนวนเงิน|المبلغ)", re.I)),
]

_NUM_TOK = re.compile(r"-?\(?\d[\d\s.,]*\d\)?%?|-?\d%?")
_STOP_ROW = re.compile(
    r"^(?:sub\s*-?\s*total|subtotal|nettobetrag|nettosumme|total|grand\s*total|celkem|součet|suma|всього|разом|итого|合计|合計|รวม|المجموع|"
    r"(?:mwst|ust|vat|tva|btw|dph|gst|sst|tax|moms|ppn|пдв|增值税|消費税)\b|thank\s*you|remarks|payment\s*terms)",
    re.I,
)


def detect_table_columns(doc: DocumentRead) -> tuple[Optional[int], list[dict[str, Any]]]:
    """Locate header row index (in doc.rows) and column header segments with x ranges & roles."""
    rows = doc.rows
    header_row_idx = None
    for i, b in enumerate(rows):
        low = b.text.lower()
        if _STOP_ROW.match(low.strip()):
            continue
        roles_found = set()
        for role, pat in _COL_ROLES:
            if pat.search(b.text):
                roles_found.add(role)
        has_desc = any(k in low for k in ("desc", "item", "product", "particulars", "bezeichnung", "popis", "name", "nm", "назван", "品", "描述", "รายการ"))
        has_num = any(k in low for k in ("qty", "quantity", "price", "amount", "menge", "preis", "cena", "amount", "množství", "金額", "数量", "单价"))
        if has_desc and (has_num or len(roles_found) >= 2):
            header_row_idx = i
            break

    if header_row_idx is None:
        return None, []

    hrow = rows[header_row_idx]
    y0, y1 = hrow.bbox[1] - 3, hrow.bbox[3] + 3
    segs = [b for b in doc.blocks if b.page == hrow.page and not (b.bbox[3] < y0 or b.bbox[1] > y1)]
    if len(segs) < 2:
        segs = [hrow]
    segs.sort(key=lambda b: b.bbox[0])

    cols: list[dict[str, Any]] = []
    for s in segs:
        role = "other"
        for r, pat in _COL_ROLES:
            if pat.search(s.text):
                role = r
                break
        cols.append({"label": s.text.strip()[:80], "role": role, "x0": s.bbox[0], "x1": s.bbox[2], "block": s})
    # If header was 1 merged block but multiple role keywords inside, split by whitespace keyword positions
    return header_row_idx, cols


def _segment_to_column(seg: TextBlock, cols: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not cols:
        return None
    cx = (seg.bbox[0] + seg.bbox[2]) / 2.0
    best = None
    best_d = None
    for c in cols:
        # Distance from center to column interval (0 if inside)
        if c["x0"] <= cx <= c["x1"]:
            d = 0.0
        else:
            d = min(abs(cx - c["x0"]), abs(cx - c["x1"]))
        if best_d is None or d < best_d:
            best_d = d
            best = c
    return best


def row_cells(doc: DocumentRead, row: TextBlock) -> list[TextBlock]:
    """The column cells (layout segments) that make up one visual row, left to right.

    Rows join every word with a space, which erases column boundaries; reading numbers from
    the joined text lets a space-tolerant number pattern glue neighbouring columns together
    ("SB-2 150 8.20 1,230.00" -> one token). Cells keep those boundaries.
    """
    h = max(1.0, row.bbox[3] - row.bbox[1])
    cells = []
    for b in doc.blocks:
        if b.page != row.page:
            continue
        overlap = min(b.bbox[3], row.bbox[3]) - max(b.bbox[1], row.bbox[1])
        if overlap >= 0.5 * min(h, max(1.0, b.bbox[3] - b.bbox[1])):
            cells.append(b)
    cells.sort(key=lambda b: b.bbox[0])
    return cells or [row]


def _extract_row_numbers_and_rates(text: str, style: str, cells: Optional[list[str]] = None) -> tuple[list[tuple[str, Decimal]], list[Decimal], list[Decimal]]:
    """Extract numeric tokens (text, Decimal) plus percent tokens (discount/tax rates).

    When ``cells`` is given, numbers are read cell by cell so tokens never span two columns.
    """
    if cells:
        nums_all: list[tuple[str, Decimal]] = []
        pct_all: list[Decimal] = []
        for cell in cells:
            n, pc, _ = _extract_row_numbers_and_rates(cell, style)
            nums_all.extend(n)
            pct_all.extend(pc)
        return nums_all, pct_all, []
    t = text.replace("\u00a0", " ")
    percents: list[Decimal] = []
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*%", t):
        try:
            percents.append(Decimal(m.group(1).replace(",", ".")))
        except Exception:
            pass
    t_clean = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", t)
    nums: list[tuple[str, Decimal]] = []
    for m in re.finditer(r"-?\(?\d[\d.,\s]*\)?", t_clean):
        tok = m.group(0)
        d = parse_money_decimal(tok, style=style)
        if d is not None:
            nums.append((tok, d))
    return nums, percents, []


def parse_global_line_items(doc: DocumentRead) -> list[dict[str, Any]]:
    """Parse line items from tables in any layout/language (fallback when legacy parser found none)."""
    rows = doc.rows
    header_idx, _ = detect_table_columns(doc)
    style = "european" if re.search(r"Rp\s*\d|Kč|CZK|грн|\bCZK\b|\bEUR\b.*\d+,\d{2}", "\n".join(b.text for b in rows), re.I) else "standard"
    candidates = rows[header_idx + 1:] if header_idx is not None else rows

    items: list[dict[str, Any]] = []
    for b in candidates:
        txt = re.sub(r"\s+", " ", b.text.strip())
        if not txt or _STOP_ROW.match(txt):
            if items and _STOP_ROW.match(txt):
                break
            continue
        low_compact = txt.lower().replace(" ", "")
        if "subtotal" in low_compact or "sub-total" in low_compact or "celkem" in low_compact or "total" in low_compact and len(txt) < 30:
            if items:
                break
            continue

        nums, percents, _ = _extract_row_numbers_and_rates(txt, style, cells=[c.text for c in row_cells(doc, b)])
        if len(nums) < 2:
            # Continuation of previous description (text line without numbers)
            if items and len(txt) > 3 and not re.search(r"\d", txt):
                items[-1]["description"] = (items[-1]["description"] + " " + txt).strip()[:500]
            continue

        # Find best (qty, price, amount) triple among last 4 numeric tokens
        best = None
        best_err = None
        last = nums[-5:]
        for i in range(len(last)):
            for j in range(i + 1, len(last)):
                for k in range(j + 1, len(last)):
                    q = last[i][1]
                    p = last[j][1]
                    a = last[k][1]
                    if q <= 0 and q >= -100000 and abs(q) > 100000:
                        continue
                    err = abs(q * p - abs(a))
                    rel = err / max(abs(a), Decimal("1"))
                    if rel < Decimal("0.03") or err <= Decimal("0.10"):
                        score = err + Decimal(str(100 - k)) * Decimal("0.0001")
                        # Rank by score (error, then prefer the rightmost amount = the line total),
                        # not raw error: "DN50 50 820.00 41,000.00" has two exact triples.
                        if best_err is None or score < best_err:
                            best_err = score
                            best = (last[i][0], q, last[j][0], p, last[k][0], a, txt.find(last[i][0]))
        if best is None:
            # 2-number row (qty or price + amount): price + amount -> qty=1
            if len(nums) >= 2:
                p = nums[-2][1]
                a = nums[-1][1]
                q = Decimal("1")
                q_s, p_s, a_s = "1", str(p), str(a)
                pos = txt.find(nums[-2][0])
                desc = txt[:max(0, pos)].strip(" -:|#0123456789.") or items and items[-1]["description"][:40] or "Item"
            else:
                continue
        else:
            q_s, q, p_s, p, a_s, a, pos = best
            desc = txt[:max(0, pos)].strip(" -:|").strip() or "Item"
            # Strip leading row index number like '1. ' or '01 ' at start
            desc = re.sub(r"^\d{1,3}[.)]?\s+", "", desc).strip()
            # Strip trailing currency codes from desc
            desc = re.sub(r"\s*(?:EUR|USD|CZK|Kč|MYR|RM|GBP|JPY|CNY|UAH|грн)$", "", desc, flags=re.I).strip()

        qty = q
        unit_price = p
        amount = a
        if abs(amount) <= 0:
            continue
        # Discount detection if more than 3 numeric tokens between price and amount
        extra_cols = extract_extra_line_columns_from_text(txt, qty, unit_price, amount, percents, style)
        sku = extra_cols.get("sku")
        if sku and desc.startswith(sku):
            desc = desc[len(sku):].strip(" -:|") or desc

        items.append({
            "description": desc[:500] or "Item",
            "sku": sku,
            "qty": qty,
            "uom": extra_cols.get("uom") or "pieces",
            "unit_price": unit_price,
            "amount": amount,
            "discount_pct": extra_cols.get("discount_pct"),
            "tax_rate": extra_cols.get("tax_rate"),
            "hs_code": extra_cols.get("hs_code"),
            "batch": extra_cols.get("batch"),
            "block": b,
            "math_ok": abs(abs(qty * unit_price) - abs(amount)) <= Decimal("0.10"),
        })
        if len(items) >= 200:
            break
    return items


def extract_extra_line_columns_from_text(text: str, qty: Decimal, unit_price: Decimal, amount: Decimal, percents: list[Decimal], style: str = "standard") -> dict[str, Any]:
    out: dict[str, Any] = {}
    # Percent columns: typically discount% then tax_rate% OR tax rate alone
    if len(percents) >= 2:
        out["discount_pct"] = str(percents[0].quantize(Decimal("0.01")))
        tr = percents[-1]
        out["tax_rate"] = str(tr if tr < Decimal("1") else tr / Decimal("100"))
    elif len(percents) == 1:
        # Tax rate is more common in invoice tables than discount
        tr = percents[0]
        out["tax_rate"] = str(tr if tr < Decimal("1") else tr / Decimal("100"))

    # HS code: 6-10 digit code with optional dots
    m_hs = re.search(r"\b(\d{4}(?:\.\d{2,4}){1,2}|\d{6,10})\b", text)
    if m_hs and len(m_hs.group(1).replace(".", "")) >= 6:
        # Avoid mistaking a large amount for HS code unless near HS label or position before qty
        before_pos = text.find(m_hs.group(1))
        q_pos = text.find(str(qty).split(".")[0])
        if (q_pos >= 0 and before_pos < q_pos) or re.search(r"\bhs\b|海关", text, re.I):
            out["hs_code"] = m_hs.group(1)

    # SKU: alphanumeric code with letters & digits and separator near start (not HS code)
    m_sku = re.search(r"\b([A-Z]{1,5}[-_/][A-Z0-9\-_/]{1,15})\b", text, re.I)
    if m_sku and not m_sku.group(1).upper().startswith(("INV", "PO", "HS")):
        out["sku"] = m_sku.group(1)

    # UOM after qty token
    m_uom = re.search(r"\d+(?:\.\d+)?\s*(pieces|pcs|pc|units|unit|kg|g|tonnes|tons|litres|liters|metres|meters|boxes|box|sets|hours|hrs|hr|m|l|ml|kpacks|pack|ks|szt|ks\.)\b", text, re.I)
    if m_uom:
        u = m_uom.group(1).lower()
        uom_map = {"pcs": "pieces", "pc": "pieces", "unit": "pieces", "units": "pieces", "m": "metres", "l": "litres", "ks": "pieces", "ks.": "pieces", "szt": "pieces", "hrs": "hours", "hr": "hours"}
        out["uom"] = uom_map.get(u, u)
    return out


def enrich_line_items_columns(doc: DocumentRead, line_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill missing extra columns (hs_code, discount_pct, tax_rate, batch, sku) on parsed line_items from row text."""
    if not line_items:
        return line_items
    rows = doc.rows
    header_idx, _ = detect_table_columns(doc)
    candidates = rows[header_idx + 1:] if header_idx is not None else rows
    body_rows = []
    for r in candidates:
        t = r.text.strip()
        if not t or _STOP_ROW.match(t.lower()):
            if body_rows and _STOP_ROW.match(t.lower()):
                break
            continue
        nums, _, _ = _extract_row_numbers_and_rates(t, "standard")
        if len(nums) >= 2:
            body_rows.append(r)

    for idx, li in enumerate(line_items):
        r = body_rows[idx] if idx < len(body_rows) else li.get("block")
        if r is None:
            continue
        style = "european" if re.search(r"Rp\s*\d|Kč|грн|,\d{2}\s*(?:EUR|Kč)", r.text) else "standard"
        nums, percents, _ = _extract_row_numbers_and_rates(r.text, style)
        extra = extract_extra_line_columns_from_text(r.text, Decimal(str(li.get("qty") or 1)), Decimal(str(li.get("unit_price") or 0)), Decimal(str(li.get("amount") or 0)), percents, style)
        for k in ("hs_code", "discount_pct", "tax_rate", "batch", "sku"):
            if not li.get(k) and extra.get(k):
                li[k] = extra[k]
        # Also detect 'Batch <code>' or 'Lot <code>' inside row text
        mb = re.search(r"(?:batch|lot|šarže)\s*[:#\-]?\s*([A-Za-z0-9\-]{2,20})\b", r.text, re.I)
        if mb and not li.get("batch"):
            li["batch"] = mb.group(1)
    return line_items


def extract_table_entities(doc: DocumentRead, line_items: list[dict[str, Any]], base_entity_fn) -> list[dict[str, Any]]:
    """Create table & table_cell entities keeping all column values with column labels & row numbers."""
    header_idx, cols = detect_table_columns(doc)
    out = []
    if header_idx is not None and cols:
        for c in cols:
            out.append(base_entity_fn(
                label="Table Column", value=c["label"], entity_type="table_column",
                block=c["block"], norm=c["role"],
            ))
    # Map body rows to columns
    rows = doc.rows
    start_i = (header_idx + 1) if header_idx is not None else 0
    row_no = 0
    for r in rows[start_i:]:
        txt = r.text.strip()
        if not txt or _STOP_ROW.match(txt.lower()):
            if row_no > 0 and _STOP_ROW.match(txt.lower()):
                break
            continue
        nums, _, _ = _extract_row_numbers_and_rates(txt, "standard")
        if len(nums) < 1 and row_no > 0:
            continue
        row_no += 1
        segs = [b for b in doc.blocks if b.page == r.page and b.bbox[1] <= r.bbox[3] and b.bbox[3] >= r.bbox[1] and abs(((b.bbox[1] + b.bbox[3]) / 2) - ((r.bbox[1] + r.bbox[3]) / 2)) < 12]
        segs.sort(key=lambda s: s.bbox[0])
        if len(segs) < 2:
            segs = [r]
        col_vals: list[str] = []
        for s in segs:
            c = _segment_to_column(s, cols)
            lbl = c["label"] if c else f"col_{len(col_vals) + 1}"
            out.append(base_entity_fn(
                label=f"Table Row {row_no}: {lbl}", value=s.text.strip(), entity_type="table_cell",
                block=s, norm=f"row={row_no};col={c['role'] if c else 'other'}",
            ))
            col_vals.append(s.text.strip())
        if col_vals:
            out.append(base_entity_fn(
                label=f"Table Row {row_no}", value=" | ".join(col_vals), entity_type="table_row",
                block=r, norm=",".join(c["role"] for c in cols) if cols else "",
            ))
        if row_no >= 200:
            break

    # Explicit parsed line item extra fields as line_field entities
    for idx, li in enumerate(line_items or [], start=1):
        for fld in ("sku", "hs_code", "discount_pct", "tax_rate", "batch", "uom"):
            v = li.get(fld)
            if v is not None and str(v) != "":
                out.append(base_entity_fn(
                    label=f"Line {idx} {fld}", value=str(v), entity_type="line_field",
                    block=li.get("block"), norm=f"line={idx};field={fld}",
                ))
    return out


def _lines_sum_matches(items: list[dict[str, Any]], subtotal: Any) -> bool:
    if not items or subtotal is None:
        return False
    try:
        total = sum((Decimal(str(i["amount"])) for i in items), Decimal("0"))
        return abs(total - Decimal(str(subtotal))) <= Decimal("0.05")
    except Exception:
        return False


def choose_line_items(legacy: list[dict[str, Any]], global_items: list[dict[str, Any]], subtotal: Any) -> list[dict[str, Any]]:
    """Pick between the legacy and the column-aware line readings.

    Legacy wins whenever it is non-empty and not contradicted; the global reading replaces it only
    when legacy lines miss the printed subtotal and the global lines hit it exactly.
    """
    if not legacy:
        return global_items
    if _lines_sum_matches(legacy, subtotal):
        return legacy
    if _lines_sum_matches(global_items, subtotal):
        return global_items
    return legacy

