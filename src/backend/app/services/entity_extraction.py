"""Capture-everything entity extractor (Stage 3 Part B).

Extracts every generic label-value pair and every table on the document into a uniform entity
shape: (label, value, normalized_value, entity_type, page, bbox, confidence, source_engine),
plus typed entities: IBAN, BIC, bank account, emails, phones, delivery order no., vehicle no.,
batch/lot, HS code, Incoterms, buyer/supplier tax IDs, variable/constant symbol, e-invoice UID, QR content,
jurisdiction info, and org-defined custom fields (any language, no code change).
"""
from __future__ import annotations

import io
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from app.services.document_blocks import DocumentRead, TextBlock
from app.services.money_locale import parse_money_decimal
from app.services.table_extraction import extract_table_entities, parse_global_line_items
from app.services.tax_packs import list_packs, load_pack, validate_tax_id_format

_IBAN_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30})(?![A-Z0-9])", re.I)
_BIC_LABEL_RE = re.compile(r"(?:\bBIC\b|\bSWIFT\b|\bBIC/SWIFT\b)\s*[:#\-]?\s*([A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)", re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<![\d])(?:\+\d{1,3}[\s\-\(\)]?)?(?:\d[\s\-\(\)]?){7,13}\d(?!\d)")
_BANK_ACCT_RE = re.compile(r"\d{1,6}-\d{2,10}/\d{4}|\d{2,6}-\d{6,16}|\d{8,20}")

_TYPED_LABEL_SPECS = [
    ("delivery_order_no", r"(?:delivery\s*order|delivery\s*note|d\.?o\.?\s*no\.?|liefernummer|lieferschein-?nr|dodací\s*list|dodaci\s*list|видаткова\s*накладна|送货单号)"),
    ("vehicle_no", r"(?:vehicle\s*(?:no|number)?|truck\s*no\.?|lorry\s*no\.?|\bSPZ\b|kennzeichen|车牌号)"),
    ("batch_lot", r"(?:batch(?:\s*no\.?)?|lot(?:\s*no\.?)?|charge(?:-nr)?|chargen-?nr|číslo\s*šarže|šarže|批次|批号|партія|серія)"),
    ("hs_code", r"(?:hs\s*code|hs-?code|\bHS\b|ht[s]?|kód\s*hs|海关编码|HS编码)"),
    ("variable_symbol", r"(?:variabiln[ií]\s*symbol|variable\s*symbol|var\.?\s*symbol|\bVS\b)"),
    ("const_symbol", r"(?:konstantn[ií]\s*symbol|constant\s*symbol|konst\.?\s*symbol|const\.?\s*symbol|\bKS\b)"),
    ("taxable_supply_date", r"(?:datum\s*uskutečnění\s*zdanitelného\s*plnění|datum\s*zdanitelného\s*plnění|\bDUZP\b|taxable\s*supply\s*date|tax\s*point)"),
    ("register_id", r"(?:\bI[CČ]\b|\bI[CČ]O\b|company\s*reg(?:istration)?\s*(?:no|id)|registration\s*number)"),
    ("payment_method", r"(?:způsob\s*úhrady|forma\s*úhrady|platba|payment\s*method|payment\s*type|zahlungsart)"),
    ("payment_terms", r"(?:payment\s*terms|terms\s*of\s*payment|zahlungsbedingungen|payment\s*conditions)"),
    ("e_invoice_uid", r"(?:myinvois\s*uid|e-?invoice\s*uid|\bUID\b|invoice\s*uuid|\bUUID\b)"),
]

_LABELLED_TAX_ID_RE = re.compile(
    r"(?:tax\s*(?:id|no|number)|vat\s*(?:no|id|reg)|gst\s*(?:no|id|reg)|gstin|sst\s*no|di[cč]|i[cč]\s*dph|ust-?idnr|btw\s*nr|trn|npwp|tin|税号|纳税人识别号|统一社会信用代码|mã\s*số\s*thuế)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-\.\s]{5,26})",
    re.I,
)


def _base_entity(label: str, value: Any, entity_type: str, block: Optional[TextBlock] = None, norm: Any = None, src_engine: str = "pdf_text", conf: Any = None) -> dict[str, Any]:
    raw = str(value).strip()
    if norm is None:
        if entity_type in ("iban", "bic", "buyer_tax_id", "supplier_tax_id", "tax_id"):
            norm = re.sub(r"\s+", "", raw).upper()
        else:
            norm = re.sub(r"\s+", " ", raw)
    bbox_json = None
    page = 1
    if block is not None:
        page = block.page
        ev = block.to_evidence(raw)
        bbox_json = json.dumps({"bbox": [round(float(x), 2) for x in block.bbox], "norm_bbox": ev["norm_bbox"]})
    c_val = Decimal(str(conf)) if conf is not None else (
        Decimal(str(round(block.conf, 4))) if block is not None and block.conf is not None else Decimal("0.990")
    )
    return {
        "label": str(label or "").strip()[:200],
        "value": raw[:1000],
        "normalized_value": (str(norm)[:1000] if norm is not None else ""),
        "entity_type": entity_type,
        "page": page,
        "bbox": bbox_json,
        "confidence": c_val,
        "source_engine": src_engine,
    }


def _valid_iban(token: str) -> bool:
    s = re.sub(r"\s+", "", token).upper()
    if not (15 <= len(s) <= 34) or not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    lengths = {"GB": 22, "DE": 22, "FR": 27, "NL": 18, "CZ": 24, "SK": 24, "AT": 20, "PL": 28, "IT": 27, "ES": 24,
               "BE": 16, "CH": 21, "SE": 24, "IE": 22, "PT": 25, "UA": 29, "AE": 23, "SA": 24, "TR": 26, "LU": 20}
    exp = lengths.get(s[:2])
    return exp is None or len(s) == exp


def _pair_label_in_value(value: str, seg_block: TextBlock, src_engine: str, emit) -> None:
    """Extract additional 'Label: Value' pairs embedded inside a captured value string."""
    for m in re.finditer(r"((?:[A-Za-zĄ-žІіЇїЄєА-Яа-я一-鿿]{1,20})(?:\s+[A-Za-zĄ-žІіЇїЄєА-Яа-я]{1,20})?)\s*:\s*([^:]{2,80})", value):
        lbl = m.group(1).strip()
        val = m.group(2).strip()
        # Value of this embedded pair ends before next embedded label — trim
        nxt = re.search(r"\s+[A-Za-zА-Яа-я][^:]{0,30}:\s", val)
        if nxt:
            val = val[:nxt.start()].strip()
        if lbl and val and not re.match(r"^\d{1,2}$", lbl):
            emit(lbl, val, "kv", seg_block, src=src_engine)


def extract_entities(
    doc: DocumentRead,
    core_fields: Optional[dict[str, Any]] = None,
    custom_fields: Optional[list[dict[str, Any]]] = None,
    source_engine: Optional[str] = None,
    file_path: Optional[str] = None,
    mime: Optional[str] = None,
    line_items: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Extract all generic + typed entities from a DocumentRead."""
    from app.services.jurisdiction import detect_jurisdiction, normalize_script_text
    from app.services.field_parser import parse_date_str

    src_engine = source_engine or doc.ocr_engine or ("pdf_text" if doc.source_type == "digital_pdf" else "rapidocr")
    blocks = list(doc.blocks)
    rows = list(doc.rows) if doc.rows else blocks
    all_b = list(blocks) + list(rows)
    core_fields = core_fields or {}
    out: list[dict[str, Any]] = []
    seen: set = set()

    def emit(label, value, entity_type, block=None, norm=None, src=src_engine):
        if value is None:
            return
        raw = str(value).strip()
        if not raw:
            return
        ent = _base_entity(label, raw, entity_type, block=block, norm=norm, src_engine=src)
        key = (ent["entity_type"], ent["label"], ent["normalized_value"], ent["page"])
        if key in seen:
            return
        seen.add(key)
        out.append(ent)

    # 1. Generic key-value pairs on every segment and row (catches ANY label in ANY language)
    for b in all_b:
        t = b.text.strip()
        if not t:
            continue
        # Skip time-like HH:MM matches as labels (handled by regex check below)
        if ":" in t or "：" in t:
            # Split into multiple 'label: value' pairs if a second label follows
            m_first = re.search(r"([^:：]{1,80})[:：]\s*(.*)$", t)
            if m_first:
                lbl_raw = m_first.group(1).strip(" :#-")
                val_raw = m_first.group(2).strip()
                # Skip clock times like 11:05
                if re.fullmatch(r"\d{1,2}", lbl_raw):
                    continue
                # Trim lbl_raw to last sensible label phrase if preceded by earlier text without delimiter
                lbl_clean = re.sub(r"^\d{1,2}\.\s+", "", lbl_raw)
                if len(lbl_clean) > 60:
                    lbl_clean = lbl_clean[-60:].strip()
                # Cut val_raw at a subsequent known label if packed on one row
                nxt_m = re.search(r"\s+(?=(?:I[CČ]|DI[CČ]|VAT|GST|SST|BIC|IBAN|SWIFT|VS|KS|Tax\s*ID|Invoice|Date|Due\s*Date|Phone|Tel|E-?mail|Variant)[^:]{0,25}:)", val_raw, re.I)
                if nxt_m:
                    extra_part = val_raw[nxt_m.start():]
                    val_raw = val_raw[:nxt_m.start()].strip()
                else:
                    extra_part = ""
                if lbl_clean and val_raw and len(val_raw) <= 400:
                    emit(lbl_clean, val_raw, "kv", b)
                    _pair_label_in_value(extra_part, b, src_engine, emit)

    # Label-only segments paired with adjacent value segment on same row (e.g. SROIE 'INVOICE NO' | ': PEGIV-1')
    for b in blocks:
        bt = b.text.strip()
        looks_label_only = (len(bt) <= 40 and (bt.endswith(":") or re.fullmatch(r"[A-Za-zĄ-žІіЇїЄєА-Яа-я ]{2,30}\s*(?:No\.?|No|Date|Number|Symbol|ID|Account|BIC|IBAN)?\s*[:：]?", bt, re.I) is not None and len(bt.split()) <= 4 and not re.search(r"\d{4,}", bt)))
        if not looks_label_only or re.search(r"\d+\.\d{2}", bt):
            continue
        lbl = bt.rstrip(":： ")
        # Skip pure words like 'Description' header cell
        if lbl.lower() in ("description", "qty", "unit price", "amount", "price", "item", "uom"):
            continue
        for nb in blocks:
            if nb is b or nb.page != b.page:
                continue
            if nb.bbox[0] >= b.bbox[2] - 5 and abs(((nb.bbox[1] + nb.bbox[3]) / 2) - ((b.bbox[1] + b.bbox[3]) / 2)) < 10:
                val = nb.text.strip().lstrip(":： ").strip()
                if val and val != lbl and len(val) <= 150 and ":" not in val[:10]:
                    emit(lbl, val, "kv", nb)
                    break

    # 2. Typed entities across all blocks & rows
    full_text_raw = "\n".join(b.text for b in blocks)
    full_text_norm = normalize_script_text(full_text_raw)

    for b in all_b:
        t = b.text
        # IBAN
        for m in _IBAN_RE.finditer(t):
            tok = m.group(1)
            if _valid_iban(tok):
                lbl_m = re.search(r"(IBAN|IBAN\s*No\.?)\s*[:#\-]?", t[:m.start()], re.I)
                lbl = lbl_m.group(1) if lbl_m else "IBAN"
                emit(lbl, tok, "iban", b, norm=re.sub(r"\s+", "", tok).upper())

        # BIC (labelled)
        for m in _BIC_LABEL_RE.finditer(t):
            bic = m.group(1).upper()
            emit("BIC", bic, "bic", b, norm=bic)

        # Email
        for m in _EMAIL_RE.finditer(t):
            emit("Email", m.group(0), "email", b, norm=m.group(0).lower())

        # Phone (labelled only to avoid matching money/quantities)
        if re.search(r"\b(?:tel|phone|telefon|tel\.|mobil)\b|电话|電話|тел\b", t, re.I) and "+" in t or (re.search(r"\b(?:tel|phone)\b", t, re.I)):
            for m in _PHONE_RE.finditer(t):
                digits = re.sub(r"\D", "", m.group(0))
                if 7 <= len(digits) <= 15:
                    emit("Phone", m.group(0).strip(), "phone", b, norm=("+" + digits if "+" in m.group(0) else digits))

        # Bank account number (labelled Czech/account patterns or non-IBAN acct)
        if re.search(r"(?:bank\s*account|account\s*(?:no|number)|a/c|acc\.?\s*no|[cč][ií]sl[oa]\s+[uú][cč]t|[cč]\.?\s*[uú][cč]t|bankkonto|konto-?nr|bank\s*acct)", t, re.I):
            # Exclude IBAN text part before matching
            t_no_iban = _IBAN_RE.sub(" ", t)
            for m in _BANK_ACCT_RE.finditer(t_no_iban):
                acct = m.group(0)
                emit("Bank Account", acct, "bank_account", b, norm=acct)

        # Incoterms
        for m in re.finditer(r"\b(EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)\b(?:\s+[A-Z][A-Za-z]+)?", t, re.I):
            emit("Incoterms", m.group(0).upper() if len(m.group(0)) == 3 else m.group(0), "incoterms", b)

        # Buyer tax ID — lines under buyer section or with buyer label
        if re.search(r"(?:bill\s*to|buyer|customer|client|odběratel|kunde|cliente|покупець|клієнт|购买方|购方)", t, re.I):
            for tm in re.finditer(r"\b([A-Z]{2}\d{8,12}|\d{8,16}|[A-Z0-9]{15})\b", t):
                cand = tm.group(1)
                if cand.isdigit() and len(cand) < 8:
                    continue
                emit("Buyer Tax ID", cand, "buyer_tax_id", b, norm=cand.replace(" ", "").upper())

        # Labelled tax IDs (generic) + register_id IČ (Czech)
        for m in _LABELLED_TAX_ID_RE.finditer(t):
            val = m.group(1).strip().split()[0] if m.group(1).strip() else ""
            # For spaced ABN keep digits/spaces compact
            raw_val = m.group(1).strip()
            compact_cand = re.sub(r"\s+", "", raw_val)
            first_tok = re.match(r"([A-Za-z0-9\-\.]{6,24})", raw_val.replace(" ", ""))
            cand = first_tok.group(1) if first_tok else compact_cand[:24]
            if cand and len(cand) >= 7 and not cand.isalpha():
                emit("Tax ID", cand, "supplier_tax_id", b, norm=cand.upper())

    # Typed labels (delivery order, vehicle, batch, HS, variable/const symbol, register id, payment method, UID)
    for b in all_b:
        t = b.text
        for etype, pat in _TYPED_LABEL_SPECS:
            m = re.search(pat + r"\s*[:#\-]?\s*(.+)$", t, re.I)
            if m:
                val = m.group(1).strip()
                val = re.split(r"\s{2,}|\s+(?:I[CČ]|DI[CČ]|BIC|IBAN|Date|VAT)\s*[:#]", val, maxsplit=1)[0].strip(" .,;")
                if val:
                    if etype == "register_id":
                        m_digits = re.search(r"\b(\d{6,10})\b", val)
                        val_use = m_digits.group(1) if m_digits else val
                    elif etype in ("variable_symbol", "const_symbol"):
                        m_v = re.search(r"\b(\d{1,20})\b", val)
                        val_use = m_v.group(1) if m_v else val
                    elif etype == "hs_code":
                        m_h = re.search(r"\b(\d{4,10}(?:\.\d{2,4})*)\b", val)
                        if not m_h:
                            continue
                        val_use = m_h.group(1)
                    else:
                        val_use = val[:120]
                    emit(etype.replace("_", " ").title(), val_use, etype, b, norm=val_use)

    # Payment terms from core fields too
    if core_fields.get("payment_terms"):
        pf = core_fields["payment_terms"]
        emit("Payment Terms", pf.value if hasattr(pf, "value") else pf.get("value"), "payment_terms", pf.block if hasattr(pf, "block") else None)

    # 3. All tables & extra line-item columns
    li = line_items if line_items is not None else []
    out.extend(extract_table_entities(doc, li, lambda label, value, entity_type, block=None, norm=None: _base_entity(label, value, entity_type, block=block, norm=norm, src_engine=src_engine)))

    # 4. Core fields mirrored into entities for unified search/export
    for k, pf in core_fields.items():
        val = pf.value if hasattr(pf, "value") else (pf.get("value") if isinstance(pf, dict) else pf)
        blk = pf.block if hasattr(pf, "block") else None
        if val is not None:
            emit(k, str(val), f"core_{k}", blk)

    # 5. Jurisdiction detection summary entity (with confidence & evidence)
    cur = None
    if core_fields.get("currency"):
        v = core_fields["currency"]
        cur = v.value if hasattr(v, "value") else v.get("value")
    tax_id_val = None
    for t_e in out:
        if t_e["entity_type"] == "supplier_tax_id":
            tax_id_val = t_e["value"]
            break
    det = detect_jurisdiction(full_text_norm, currency=cur, tax_id=tax_id_val)
    emit("Detected Tax Jurisdiction", det["country"] or "unknown", "jurisdiction", None, norm=json.dumps({"country": det["country"], "confidence": det["confidence"], "evidence": det["evidence"]}, ensure_ascii=False))

    # 6. Org-defined custom fields (any language, no code change)
    for cf in custom_fields or []:
        for ent in extract_custom_field_from_doc(doc, cf, src_engine=src_engine):
            key = (ent["entity_type"], ent["label"], ent["normalized_value"], ent["page"])
            if key not in seen:
                seen.add(key)
                out.append(ent)

    # 7. QR content via OpenCV QRCodeDetector (Apache-2.0, already dependency) when file path given
    if file_path:
        for q in extract_qr_texts(file_path, mime):
            emit("QR Content", q, "qr_content", None, norm=q)

    return out


def extract_custom_field_from_doc(doc: DocumentRead, cf_def: dict[str, Any], src_engine: str = "ocr") -> list[dict[str, Any]]:
    """Extract one org-defined custom field from doc blocks using its name/synonyms (any language)."""
    name = cf_def["name"]
    synonyms = cf_def.get("synonyms") or []
    if isinstance(synonyms, str):
        try:
            synonyms = json.loads(synonyms)
        except Exception:
            synonyms = [s.strip() for s in synonyms.split(",") if s.strip()]
    terms = [str(name)] + [str(s) for s in synonyms if s]
    ftype = str(cf_def.get("field_type") or "text").lower()
    custom_regex = cf_def.get("regex_pattern")
    out = []

    blocks = list(doc.blocks) + list(doc.rows)
    for b in blocks:
        t = b.text
        found_val = None
        matched_label = name

        if custom_regex:
            m = re.search(custom_regex, t, re.I)
            if m:
                found_val = m.group(1) if m.groups() else m.group(0)

        if found_val is None:
            for term in terms:
                if not term:
                    continue
                m = re.search(re.escape(term) + r"\s*[:#\-：]?\s*(.+)$", t, re.I)
                if m:
                    val = m.group(1).strip(" :#-\t")
                    # Cut trailing other label if separated by wide spaces or next capitalized label
                    val = re.split(r"\s{2,}", val)[0].strip()
                    if val and val.lower() != term.lower():
                        found_val = val
                        matched_label = term
                        break

        if found_val is None:
            continue
        norm = found_val
        if ftype in ("money", "number", "decimal"):
            d = parse_money_decimal(found_val, style="standard")
            if d is None:
                continue
            norm = str(d)
            found_val = str(d) if ftype == "number" else f"{d:.2f}"
        elif ftype == "date":
            from app.services.tax_text_parse import parse_date_str_global
            iso = parse_date_str_global(found_val.split()[0])
            if not iso:
                continue
            norm = iso
        elif ftype == "email":
            m_e = _EMAIL_RE.search(found_val)
            if not m_e:
                continue
            found_val = m_e.group(0)
            norm = found_val.lower()

        out.append(_base_entity(
            label=name, value=found_val[:200], entity_type=f"custom:{name}",
            block=b, norm=norm, src_engine=src_engine,
        ))
        # Only one match per custom field definition (first grounded match on document)
        break
    return out


def extract_qr_texts(file_path: str, mime: Optional[str] = None) -> list[str]:
    """Decode QR codes from PDF pages or image using OpenCV QRCodeDetector (local, offline)."""
    try:
        import cv2
        import numpy as np
        from PIL import Image
    except Exception:
        return []

    results: list[str] = []
    try:
        p = Path(file_path)
        if not p.exists():
            return []
        imgs = []
        if mime and mime.startswith("image/") or p.suffix.lower() in (".png", ".jpg", ".jpeg"):
            raw = p.read_bytes()
            arr = np.frombuffer(raw, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                imgs.append(img)
        elif p.suffix.lower() == ".pdf" or (mime == "application/pdf"):
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(p))
            try:
                for i in range(min(len(pdf), 5)):
                    pil = pdf[i].render(scale=150 / 72).to_pil().convert("RGB")
                    imgs.append(cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR))
            finally:
                pdf.close()
        det = cv2.QRCodeDetector()
        for im in imgs:
            ok, decoded_info, _, _ = det.detectAndDecodeMulti(im)
            if ok and decoded_info:
                for d in decoded_info:
                    if d and d not in results:
                        results.append(d)
    except Exception:
        return results
    return results


def load_custom_fields(db, org_id) -> list[dict[str, Any]]:
    """Load active org-defined custom field definitions for extraction."""
    from app.models.extraction import CustomFieldDefinition
    rows = db.query(CustomFieldDefinition).filter(
        CustomFieldDefinition.org_id == org_id, CustomFieldDefinition.is_active == True
    ).all()
    out = []
    for r in rows:
        try:
            syns = json.loads(r.synonyms or "[]")
        except Exception:
            syns = []
        out.append({
            "id": str(r.id), "name": r.name, "synonyms": syns,
            "field_type": r.field_type, "regex_pattern": r.regex_pattern,
        })
    return out
