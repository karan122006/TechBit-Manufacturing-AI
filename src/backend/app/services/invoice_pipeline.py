"""Unified invoice extraction pipeline — cheap path first, smart path only when needed.

Pipeline:
  1. Digital PDF with text layer -> pdfplumber + pypdfium2 (NO OCR).
  2. Scans / phone photos -> OCR option:
       - 'rapidocr'  : RapidOCR PP-OCRv5 mobile on ONNX Runtime (CPU)
       - 'glm_ocr'   : GLM-OCR (0.9B via Ollama) + RapidOCR boxes/scores for evidence
       - 'hybrid'    : RapidOCR first; if deterministic parse misses key fields, escalate to GLM-OCR
  3. Deterministic field & line parsing (+ supplier memory label patterns).
  4. Grounding gate (value must appear in document text) + derived confidence.
  5. Small local LLM via Ollama (structured JSON) ONLY for missing fields, if enabled.

Money is Decimal. Pipeline NEVER approves an invoice.
"""
from __future__ import annotations

import time
from pathlib import Path
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

from app.config import settings
from app.services.document_blocks import (
    DocumentRead,
    read_digital_pdf_blocks,
    read_ocr_blocks_glmocr,
    read_ocr_blocks_rapidocr,
)
from app.services.field_parser import (
    FIELD_FLOOR,
    ParsedField,
    finalize_fields,
    llm_fill_missing_fields,
    parse_header_fields_deterministic,
    parse_line_items,
    parse_supplier_name,
)


@dataclass
class InvoiceExtractionResult:
    fields: dict[str, ParsedField] = field(default_factory=dict)
    line_items: list[dict[str, Any]] = field(default_factory=list)
    source_type: str = "digital_pdf"
    ocr_engine: str = "none"
    used_llm_fallback: bool = False
    used_supplier_memory: bool = False
    duration_seconds: float = 0.0
    full_text: str = ""
    gate_failures: list[str] = field(default_factory=list)
    document_read: Optional[Any] = None

    def all_review_fields(self) -> list[str]:
        out = []
        for k, pf in self.fields.items():
            if pf.validation_status != "validated" or pf.confidence < FIELD_FLOOR:
                out.append(k)
        for g in self.gate_failures:
            tag = f"gate:{g[:60]}"
            if tag not in out:
                out.append(tag)
        return out

    @property
    def requires_review(self) -> bool:
        return len(self.all_review_fields()) > 0

    @property
    def doc_confidence(self) -> Decimal:
        confs = [pf.confidence for pf in self.fields.values()]
        return sum(confs) / len(confs) if confs else Decimal("0")


# Shared cached RapidOCR engine (avoid reloading ONNX models per call)
_RAPID_ENGINE = None


def _get_rapid_engine():
    global _RAPID_ENGINE
    if _RAPID_ENGINE is None:
        import os
        import onnxruntime as _ort
        from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        use_dml = os.environ.get("OCR_USE_DML", "0") == "1" and "DmlExecutionProvider" in _ort.get_available_providers()
        _RAPID_ENGINE = RapidOCR(params={
            "EngineConfig.onnxruntime.use_dml": use_dml,
            "EngineConfig.onnxruntime.intra_op_num_threads": 1 if use_dml else 4,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Global.use_cls": False,
            "Global.text_score": 0.5,
            "Global.log_level": "error",
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.MOBILE,
            "Det.limit_type": "max",
            "Det.limit_side_len": 960,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.EN,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.rec_batch_num": 16,
        })
    return _RAPID_ENGINE


def _get_doc_context(db, org_id) -> dict[str, Any]:
    from app.models.purchase_order import PurchaseOrder
    from app.models.supplier import Supplier

    pos = db.query(PurchaseOrder.po_number).filter(PurchaseOrder.org_id == org_id).all()
    sups = db.query(Supplier).filter(Supplier.org_id == org_id, Supplier.is_active == True).all()
    return {
        "known_po_numbers": {r[0] for r in pos if r[0]},
        "known_suppliers": [(s.id, s.display_name) for s in sups],
        "known_supplier_names": [s.display_name for s in sups],
    }


def _alnum_cmp(v) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", str(v).lower())


def sup_pf_map(sup_pf):
    return {"supplier_name": sup_pf} if sup_pf is not None else {}


def _read_glm_texts_by_page(file_path: str, mime: str, glm_model: str) -> dict[str, str]:
    from app.services.document_blocks import render_pdf_pages_png, glm_ocr_read_text
    import tempfile

    out: dict[str, str] = {}
    if mime.startswith("image/") or file_path.lower().endswith((".png", ".jpg", ".jpeg")):
        raw_list = [(Path(file_path).read_bytes(), 1)]
    else:
        # Render into a temporary dir inside workspace and clean up immediately (no leftover PNG folders)
        backend_dir = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory(dir=str(backend_dir)) as td:
            rendered = render_pdf_pages_png(file_path, dpi=150, out_dir=td)
            raw_list = [(b, i) for i, (b, _) in enumerate(rendered, start=1)]
            for raw, pg in raw_list:
                txt = glm_ocr_read_text(raw, model=glm_model)
                if txt.strip():
                    out[pg] = txt
        return out

    for raw, pg in raw_list:
        txt = glm_ocr_read_text(raw, model=glm_model)
        if txt.strip():
            out[pg] = txt
    return out


def run_invoice_extraction(
    file_path: str,
    mime: str,
    db=None,
    org_id=None,
    ocr_option: str = "hybrid",
    use_llm_fallback: bool = False,
    llm_model: str = "qwen2.5:0.5b",
    glm_model: str = "glm-ocr:q8_0",
    field_mode: str = "deterministic",
) -> InvoiceExtractionResult:
    """Run full extraction pipeline and return fields with evidence + confidence."""
    t_start = time.perf_counter()

    # Context for PO-exists and supplier-known checks
    ctx: dict[str, Any] = {
        "known_po_numbers": set(),
        "known_suppliers": [],
        "known_supplier_names": [],
        "supplier_labels": {},
        "own_org_name": None,
    }
    if db is not None and org_id is not None:
        ctx.update(_get_doc_context(db, org_id))
        from app.models.org import Organization
        org = db.query(Organization).filter(Organization.id == org_id).first()
        if org:
            ctx["own_org_name"] = org.name

    is_image = mime.startswith("image/") or file_path.lower().endswith((".png", ".jpg", ".jpeg"))

    # --- Path 1: Digital PDF (cheap path) ---
    doc: DocumentRead
    ocr_engine_label = "none"
    if not is_image:
        try:
            digital_doc = read_digital_pdf_blocks(file_path)
            if len(digital_doc.full_text.strip()) >= 30:
                doc = digital_doc
                ocr_engine_label = "pdf_text_layer(pdfplumber+pypdfium2)"
            else:
                doc = DocumentRead(source_type="image_ocr")
        except Exception:
            # Corrupt or invalid PDF — fall through to OCR/manual fallback without crashing
            doc = DocumentRead(source_type="image_ocr")
    else:
        doc = DocumentRead(source_type="image_ocr")

        # --- Path 2: Scans / images / PDFs without text layer ---
    glm_text_by_page: dict[int, str] = {}

    if doc.source_type == "image_ocr":
        try:
            if ocr_option == "multilingual":
                from app.services.multilingual_ocr import read_multiscript_blocks
                doc = read_multiscript_blocks(file_path, mime, threads=1)
                ocr_engine_label = doc.ocr_engine or "multilingual_rapidocr"
            elif ocr_option == "rapidocr":
                doc = read_ocr_blocks_rapidocr(file_path, mime, engine=_get_rapid_engine())
                ocr_engine_label = doc.ocr_engine or "rapidocr_ppocrv5"
            elif ocr_option == "glm_ocr":
                doc = read_ocr_blocks_rapidocr(file_path, mime, engine=_get_rapid_engine())
                glm_text_by_page = _read_glm_texts_by_page(file_path, mime, glm_model)
                ocr_engine_label = f"rapidocr_ppocrv5+glm-ocr({glm_model})"
            else:
                # hybrid: RapidOCR first; call GLM-OCR only if string fields look noisy or key fields missing
                doc = read_ocr_blocks_rapidocr(file_path, mime, engine=_get_rapid_engine())
                r_fields, _ = parse_header_fields_deterministic(doc)
                r_lines = parse_line_items(doc)
                missing_core = not r_fields.get("invoice_number") or not r_fields.get("total")
                # Escalate to GLM-OCR when core missing OR for phone photos (where small text UIDs smudge)
                is_photo = file_path.lower().endswith((".jpg", ".jpeg")) or mime == "image/jpeg"
                if missing_core or is_photo:
                    glm_text_by_page = _read_glm_texts_by_page(file_path, mime, glm_model)
                    ocr_engine_label = f"hybrid_rapidocr+glm-ocr({glm_model})"
                else:
                    ocr_engine_label = "hybrid_rapidocr"
        except Exception:
            doc = DocumentRead(source_type="image_ocr", blocks=[])
            ocr_engine_label = "extraction_fallback_manual"

    # Deterministic header parsing on spatial blocks
    hdr_fields, _ = parse_header_fields_deterministic(doc)

    # If GLM-OCR text available (glm_ocr or hybrid-escalated): use as supplement for string codes / missing fields
    if glm_text_by_page:
        from app.services.document_blocks import TextBlock as _TB
        from app.services.field_parser import value_appears_in_text, _find_block_for_value, compute_confidence

        glm_blocks = []
        for pg, gtxt in sorted(glm_text_by_page.items()):
            ps = next((b.page_size for b in doc.blocks if b.page == pg), [1240, 1754])
            for ln in gtxt.split("\n"):
                ln = ln.strip()
                if ln:
                    glm_blocks.append(_TB(text=ln, page=pg, bbox=[0, 0, ps[0], 20], page_size=ps, conf=None))
        g_doc = DocumentRead(blocks=glm_blocks, source_type="image_ocr", ocr_engine="glm_text")
        g_fields, _ = parse_header_fields_deterministic(g_doc)
        # Also parse supplier_name from GLM letterhead lines only if RapidOCR missed supplier (handled below)
        g_full = "\n".join(ln.text for ln in glm_blocks)

        for fname in ("invoice_number", "myinvois_uid", "due_date", "invoice_date", "po_number", "total", "subtotal", "tax"):
            gp = g_fields.get(fname)
            if gp is None:
                continue
            # Ground GLM value in GLM text (it comes from OCR reading of document)
            if not value_appears_in_text(gp.value, fname, g_full):
                continue
            # Prefer GLM value for hard string codes (invoice_number, myinvois_uid) if different from spatial OCR
            # OR fill missing fields
            if fname in ("invoice_number", "myinvois_uid") or fname not in hdr_fields:
                # Find spatial evidence block in RapidOCR for bbox + measured OCR score
                ev_block = _find_block_for_value(gp.value, fname, doc.blocks)
                if ev_block is None and hdr_fields.get(fname) is not None:
                    # Keep existing block if values equivalent after alnum normalize
                    existing_pf = hdr_fields[fname]
                    if _alnum_cmp(existing_pf.value) == _alnum_cmp(gp.value):
                        ev_block = existing_pf.block
                pf = ParsedField(
                    field_name=fname, value=gp.value, confidence=Decimal("0"),
                    source="ocr_glmocr", block=ev_block,
                )
                hdr_fields[fname] = pf

    sup_pf = parse_supplier_name(doc, ctx["known_suppliers"], ctx["own_org_name"])
    if sup_pf:
        hdr_fields["supplier_name"] = sup_pf
    elif glm_text_by_page and db is not None and org_id is not None:
        # Fallback: match known DB supplier names appearing in GLM text
        gtxt_all = "\n".join(glm_text_by_page.values()).lower()
        g_compact = _alnum_cmp(gtxt_all)
        for sid, sname in ctx["known_suppliers"]:
            if _alnum_cmp(sname) and _alnum_cmp(sname) in g_compact:
                hdr_fields["supplier_name"] = ParsedField("supplier_name", sname, Decimal("0"), "ocr_glmocr", None)
                break

    # Supplier memory — resolve supplier_id to apply learned label patterns
    used_memory = False
    if db is not None and org_id is not None and hdr_fields.get("supplier_name") is not None:
        from app.services.field_parser import load_supplier_label_memory
        sup_name = str(hdr_fields["supplier_name"].value).lower()
        matched_sup = None
        for sid, sname in ctx["known_suppliers"]:
            if _alnum_cmp(sname) and (_alnum_cmp(sname) in _alnum_cmp(sup_name) or _alnum_cmp(sup_name) in _alnum_cmp(sname)):
                matched_sup = sid
                break
        if matched_sup:
            labels = load_supplier_label_memory(db, org_id, matched_sup)
            if labels:
                used_memory = True
                hdr_fields, _ = parse_header_fields_deterministic(doc, supplier_labels=labels)
                if "supplier_name" in sup_pf_map(sup_pf):
                    hdr_fields["supplier_name"] = sup_pf

    # Line items deterministic
    line_items = parse_line_items(doc)

    # Global multilingual fallback ONLY for fields still missing (never overwrites legacy values)
    from app.services.tax_text_parse import parse_global_money_fallback
    hdr_fields = parse_global_money_fallback(hdr_fields, doc)
    # One reading of the totals area for every layout; only used when the values above don't add up.
    from app.services.summary_amounts import reconcile_summary_fields
    hdr_fields = reconcile_summary_fields(hdr_fields, doc)
    # Line items: keep the legacy parser's lines unless they don't add up to the subtotal and the
    # column-aware global parser's lines do (legacy lines used to win even when clearly wrong).
    from app.services.table_extraction import parse_global_line_items, choose_line_items
    sub_pf = hdr_fields.get("subtotal")
    line_items = choose_line_items(line_items, parse_global_line_items(doc), sub_pf.value if sub_pf else None)

    # Grounding + derived confidence
    extra_gt = "\n".join(glm_text_by_page.values()) if glm_text_by_page else ""
    hdr_fields = finalize_fields(hdr_fields, line_items, doc, ctx, extra_grounding_text=extra_gt)

    # LLM fallback ONLY for missing fields
    required_for_fallback = [k for k in ("invoice_number", "invoice_date", "total", "supplier_name") if k not in hdr_fields]
    # Also include po_number if PO label exists in text but value wasn't parsed
    if "po_number" not in hdr_fields and any("po" in b.text.lower() for b in doc.blocks):
        required_for_fallback.append("po_number")

    used_llm = False
    if field_mode == "llm_primary":
        # Ask LLM for ALL header fields; grounding gate rejects anything not in document text
        all_keys = ["invoice_number", "supplier_name", "invoice_date", "due_date", "po_number", "subtotal", "tax", "total", "myinvois_uid"]
        empty_fields: dict[str, ParsedField] = {}
        llm_fields = llm_fill_missing_fields(doc, empty_fields, all_keys, model=llm_model)
        # Merge: keep deterministic supplier_name (layout-aware) unless LLM grounded; prefer deterministic for fields LLM missed
        for k in all_keys:
            if k == "supplier_name":
                # Prefer supplier from spatial layout, fall back to LLM
                if k not in hdr_fields and k in llm_fields:
                    hdr_fields[k] = llm_fields[k]
            elif k in llm_fields:
                hdr_fields[k] = llm_fields[k]
        used_llm = len(llm_fields) > 0
        # Re-run grounding + derived confidence on merged fields
        hdr_fields = finalize_fields(hdr_fields, line_items, doc, ctx, extra_grounding_text=extra_gt)
    elif use_llm_fallback and required_for_fallback:
        before_keys = set(hdr_fields.keys())
        hdr_fields = llm_fill_missing_fields(doc, hdr_fields, required_for_fallback, model=llm_model)
        used_llm = len(hdr_fields) > len(before_keys)

    # Stage 2 Task 3: shared deterministic extraction gate (must pass ALL checks to skip human review)
    from app.services.extraction_gate import evaluate_extraction_gate
    from app.services.jurisdiction import detect_currency_code, detect_jurisdiction
    from app.services.tax_packs import load_pack, valid_rates_for_date

    po_exists: Optional[bool] = None
    po_supplier_match: Optional[bool] = None
    if db is not None and org_id is not None:
        from sqlalchemy import func as _func
        from app.models.purchase_order import PurchaseOrder as _PO
        from app.models.supplier import Supplier as _Sup
        from app.services.supplier_identity import norm_company_name as _ncn

        po_val = str(hdr_fields["po_number"].value).strip() if "po_number" in hdr_fields else None
        po_row = None
        if po_val:
            po_row = db.query(_PO).filter(_PO.org_id == org_id, _PO.po_number == po_val).first()
            if po_row is None:
                po_row = db.query(_PO).filter(_PO.org_id == org_id, _func.upper(_PO.po_number) == po_val.upper()).first()
        po_exists = po_row is not None
        if po_row is not None:
            po_sup = db.query(_Sup).filter(_Sup.id == po_row.supplier_id).first()
            inv_sup_name = str(hdr_fields["supplier_name"].value) if "supplier_name" in hdr_fields else None
            if po_sup and inv_sup_name:
                po_supplier_match = _ncn(po_sup.display_name) == _ncn(inv_sup_name)
            else:
                po_supplier_match = False

    gate_ccy = detect_currency_code(doc.full_text)
    gate_det = detect_jurisdiction(doc.full_text, currency=gate_ccy)
    gate_rates = None
    if gate_det.get("country"):
        gate_rates = valid_rates_for_date(
            load_pack(gate_det["country"]),
            hdr_fields.get("invoice_date").value if hdr_fields.get("invoice_date") else None,
            doc_text=doc.full_text,
        )
    elif gate_ccy and gate_ccy != "MYR":
        gate_rates = []
    from app.services.invoice_assessment import assess_extracted
    tax_verdict = assess_extracted(hdr_fields, line_items, doc.full_text)
    gate_passed, gate_failures, gate_review_fields = evaluate_extraction_gate(
        hdr_fields, line_items, doc.source_type, po_exists=po_exists, po_supplier_match=po_supplier_match,
        allowed_tax_rates=gate_rates, tax_country=gate_det.get("country"), tax_verdict=tax_verdict,
    )
    for fname in gate_review_fields:
        if fname in hdr_fields and hdr_fields[fname].source != "human":
            hdr_fields[fname].validation_status = "pending_review"

    duration = time.perf_counter() - t_start
    return InvoiceExtractionResult(
        fields=hdr_fields,
        line_items=line_items,
        source_type=doc.source_type,
        ocr_engine=ocr_engine_label,
        used_llm_fallback=used_llm,
        used_supplier_memory=used_memory,
        duration_seconds=duration,
        full_text=doc.full_text,
        gate_failures=gate_failures if not gate_passed else [],
        document_read=doc,
    )
