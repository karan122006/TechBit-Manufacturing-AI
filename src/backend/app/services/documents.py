"""Invoice document processing service (Phase 3B).

Secure uploads, file validation, hashing, OCR/parsing, field extraction with confidence,
manual correction, and optional cloud AI — with manual entry always available.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.models.audit import AuditLogCreate
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.matching import normalize_invoice_number

# Configuration
ALLOWED_MIME_TYPES = {
    "application/pdf": [".pdf"],
    "image/png": [".png"],
    "image/jpeg": [".jpg", ".jpeg"],
}
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
CONFIDENCE_FIELD_FLOOR = Decimal("0.75")  # Below this enters review
CONFIDENCE_DOC_GATE = Decimal("0.90")


def get_uploads_dir(org_id: UUID) -> Path:
    """Get the upload directory for an organization inside the workspace."""
    base_dir = Path(settings.database_url.replace("sqlite:///", "")).parent
    uploads_dir = base_dir / "uploads" / str(org_id)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    return uploads_dir


def compute_sha256(file_bytes: bytes) -> str:
    """Compute SHA-256 hash of file content."""
    return hashlib.sha256(file_bytes).hexdigest()


def _optional_decimal(v: Any) -> Optional[Decimal]:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except Exception:
        return None


def detect_currency_code_global(text: str) -> Optional[str]:
    from app.services.jurisdiction import detect_currency_code
    return detect_currency_code(text or "")


def persist_invoice_entities(db: Session, org_id: UUID, invoice_id: UUID, document: Document, ext: Any, field_records: dict, line_items: list) -> list:
    """Extract all entities from DocumentRead and persist them to extracted_entities table."""
    from app.models.extraction import ExtractedEntity
    from app.services.entity_extraction import extract_entities, load_custom_fields
    from app.services.document_blocks import DocumentRead, TextBlock

    doc_read = getattr(ext, "document_read", None)
    if doc_read is None:
        doc_read = DocumentRead(blocks=[], row_blocks=[], source_type="digital_pdf")
        if getattr(ext, "full_text", ""):
            for i, ln in enumerate(str(ext.full_text).splitlines()):
                if ln.strip():
                    tb = TextBlock(text=ln.strip(), page=1, bbox=[40, 40 + i * 18, 550, 56 + i * 18], page_size=[595, 842])
                    doc_read.blocks.append(tb)
                    doc_read.row_blocks.append(tb)

    cfs = load_custom_fields(db, org_id)
    ents = extract_entities(
        doc_read, core_fields=field_records, custom_fields=cfs,
        source_engine=getattr(ext, "ocr_engine", None) or "pipeline",
        file_path=document.storage_path if document else None,
        mime=document.mime if document else None,
        line_items=line_items,
    )
    rows = []
    for e in ents:
        rows.append(ExtractedEntity(
            org_id=org_id, invoice_id=invoice_id, document_id=document.id if document else None,
            label=e["label"][:300] if e["label"] else None,
            value=e["value"], normalized_value=e.get("normalized_value"),
            entity_type=e["entity_type"], page=e.get("page") or 1,
            bbox=e.get("bbox"), confidence=e.get("confidence") or Decimal("0.99"),
            source_engine=str(e.get("source_engine") or "unknown")[:120],
        ))
    db.add_all(rows)
    db.flush()
    return rows


def validate_file(filename: str, content_type: str, size_bytes: int) -> None:
    """Validate file type and size. Raises ValueError on invalid."""
    ext = os.path.splitext(filename.lower())[1]
    allowed_exts = [e for exts in ALLOWED_MIME_TYPES.values() for e in exts]

    if ext not in allowed_exts:
        raise ValueError(f"File type '{ext}' not allowed. Allowed: {allowed_exts}")

    if content_type not in ALLOWED_MIME_TYPES:
        raise ValueError(f"MIME type '{content_type}' not allowed.")

    if size_bytes > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"File size {size_bytes} exceeds max {MAX_FILE_SIZE_BYTES} bytes")

    if size_bytes == 0:
        raise ValueError("File is empty")


def save_uploaded_file(
    db: Session,
    org_id: UUID,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    actor_id: Optional[UUID] = None,
) -> Document:
    """Save uploaded file inside workspace and create Document record."""
    # Validate
    validate_file(filename, content_type, len(file_bytes))

    sha256 = compute_sha256(file_bytes)

    # Check for duplicate file hash (same org) — reuse existing document (idempotent)
    existing = (
        db.query(Document)
        .filter(Document.org_id == org_id, Document.sha256 == sha256)
        .first()
    )
    if existing:
        return existing

    upload_dir = get_uploads_dir(org_id)
    file_uuid = uuid.uuid4().hex
    ext = os.path.splitext(filename)[1].lower()
    stored_filename = f"{file_uuid}{ext}"
    storage_path = str(upload_dir / stored_filename)

    # Write file inside workspace
    with open(storage_path, "wb") as f:
        f.write(file_bytes)

    doc = Document(
        org_id=org_id,
        channel="upload",
        storage_path=storage_path,
        sha256=sha256,
        mime=content_type,
        original_filename=filename,
        received_at=datetime.now(timezone.utc),
    )
    db.add(doc)
    db.flush()

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="document.uploaded",
        entity_type="document",
        entity_id=str(doc.id),
        before=None,
        after={
            "filename": filename,
            "mime": content_type,
            "sha256": sha256,
            "size_bytes": len(file_bytes),
        },
        reason="Invoice document uploaded",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(doc)
    return doc


def create_invoice_from_document(
    db: Session,
    org_id: UUID,
    document_id: UUID,
    extracted_data: Optional[dict] = None,
    manual_overrides: Optional[dict] = None,
    actor_id: Optional[UUID] = None,
    ocr_provider: Optional[str] = None,
    use_llm_fallback: bool = True,
) -> Invoice:
    """Create an Invoice from a Document using the unified extraction pipeline.

    - Digital PDFs read via pypdfium2 + pdfplumber text layer (no OCR).
    - Scans/images read via OCR (RapidOCR PP-OCRv5 / GLM-OCR per ocr_provider setting).
    - Fields grounded in document text, with derived confidence and bbox evidence.
    - Human overrides always win (source='human').
    """
    from app.services.invoice_pipeline import run_invoice_extraction

    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.org_id == org_id)
        .first()
    )
    if not doc:
        raise ValueError("Document not found")

    # Map legacy provider aliases to new ocr_option names
    opt_map = {
        "rapidocr": "rapidocr",
        "glm_ocr": "glm_ocr",
        "glm-ocr": "glm_ocr",
        "hybrid": "hybrid",
        "multilingual": "multilingual",
        "none": "rapidocr",
    }
    ocr_opt = opt_map.get((ocr_provider or settings.ocr_provider or "hybrid").lower(), "hybrid")

    ext = run_invoice_extraction(
        doc.storage_path,
        doc.mime,
        db=db,
        org_id=org_id,
        ocr_option=ocr_opt,
        use_llm_fallback=use_llm_fallback,
        llm_model=getattr(settings, "ollama_model", None) or "qwen2.5:0.5b",
        glm_model=getattr(settings, "glm_ocr_model", None) or "glm-ocr:q8_0",
    )
    extraction_source = ext.ocr_engine

    # Build uniform field records
    field_records: dict[str, dict[str, Any]] = {}
    for fname, pf in ext.fields.items():
        field_records[fname] = {
            "value": str(pf.value),
            "confidence": Decimal(str(pf.confidence)),
            "source": pf.source,
            "evidence": pf.evidence_dict(),
            "validation_status": pf.validation_status,
        }

    line_items = list(ext.line_items or [])

    # Apply manual overrides (human input — confirmed)
    if manual_overrides:
        for key, value in manual_overrides.items():
            if value is None:
                continue
            if key in ("invoice_date", "due_date"):
                # Accept YYYY-MM-DD strings or ISO dates
                s_val = value.isoformat() if hasattr(value, "isoformat") else str(value)
            elif key in ("total", "tax", "subtotal", "freight"):
                s_val = f"{Decimal(str(value)):.2f}"
            else:
                s_val = str(value)

            field_records[key] = {
                "value": s_val,
                "confidence": Decimal("1.000"),
                "source": "human",
                "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": s_val, "source": "human"},
                "validation_status": "validated",
            }

    # Apply extracted_data (explicit structured API input)
    if extracted_data:
        for key, value in extracted_data.items():
            if key == "lines":
                line_items = value
            elif value is not None:
                field_records[key] = {
                    "value": str(value),
                    "confidence": Decimal("1.000"),
                    "source": "human" if "manual" not in str(key) else "rule",
                    "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": str(value)},
                    "validation_status": "validated",
                }

    # Stage 2 Task 2: strict supplier identity resolution (never loose overlap or fuzzy auto-link)
    from app.services.supplier_identity import (
        check_bank_detail_change, check_po_supplier_consistency, extract_bank_account,
        extract_sst_or_tax_id, norm_company_name, resolve_supplier_identity,
    )

    full_text = getattr(ext, "full_text", "") or ""
    doc.ocr_text = full_text
    supplier_name_val = field_records.get("supplier_name", {}).get("value")
    sst_override = None
    if manual_overrides and manual_overrides.get("sst_number"):
        sst_override = str(manual_overrides["sst_number"])
    sst_val = sst_override or extract_sst_or_tax_id(full_text)

    identity_issues: list[dict[str, Any]] = []
    has_supplier_evidence = bool(supplier_name_val) or bool(sst_val) or len(line_items) > 0
    supplier_id = None
    resolution = None
    if has_supplier_evidence:
        resolution = resolve_supplier_identity(
            db, org_id, supplier_name=supplier_name_val, sst_value=sst_val, full_text=full_text,
        )
        supplier_id = resolution["supplier_id"]
        identity_issues.extend(resolution["issues"])

    # Human explicit supplier_id override always wins (human verified identity)
    if manual_overrides and manual_overrides.get("supplier_id"):
        sid = UUID(str(manual_overrides["supplier_id"]))
        human_sup = db.query(Supplier).filter(Supplier.id == sid, Supplier.org_id == org_id).first()
        if human_sup:
            supplier_id = human_sup.id
            identity_issues = [i for i in identity_issues if i["type"] != "unknown_supplier"]

    # Resolve PO ONLY by explicit po_number (never fallback to supplier's latest open PO)
    po_ref_val = None
    for k in ("po_number", "po_reference"):
        if k in field_records:
            po_ref_val = field_records[k]["value"]
            break
    po_id = None
    po_obj = None
    if po_ref_val:
        po_obj = (
            db.query(PurchaseOrder)
            .filter(PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == str(po_ref_val).strip())
            .first()
        )
        if po_obj:
            po_id = po_obj.id

    # Confidence summary
    confidences = [f["confidence"] for f in field_records.values()]
    doc_confidence = (sum(confidences) / len(confidences)).quantize(Decimal("0.001")) if confidences else Decimal("0")

    inv_number = field_records.get("invoice_number", {}).get("value", "UNKNOWN")
    inv_date_str = field_records.get("invoice_date", {}).get("value")
    inv_date = date.fromisoformat(inv_date_str) if inv_date_str else None
    due_date_str = field_records.get("due_date", {}).get("value")
    due_date = date.fromisoformat(due_date_str) if due_date_str else None

    # Stage 2 Task 4: extract terms & derive missing terms or due_date from the other
    from app.services.payment_terms import check_contract_deviation, resolve_terms_and_due_date

    terms_in = field_records.get("payment_terms", {}).get("value")
    payment_terms_val, due_date = resolve_terms_and_due_date(
        str(terms_in) if terms_in is not None else None, due_date, inv_date,
    )
    if payment_terms_val:
        if "payment_terms" in field_records:
            field_records["payment_terms"]["value"] = payment_terms_val
        else:
            field_records["payment_terms"] = {
                "value": payment_terms_val, "confidence": Decimal("1.000"), "source": "rule",
                "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": f"Derived from due date {due_date}"},
                "validation_status": "validated",
            }
    if due_date is not None and "due_date" not in field_records:
        field_records["due_date"] = {
            "value": due_date.isoformat(), "confidence": Decimal("1.000"), "source": "rule",
            "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": f"Derived from invoice date {inv_date} + terms {payment_terms_val}"},
            "validation_status": "validated",
        }

    subtotal = Decimal(str(field_records["subtotal"]["value"])) if "subtotal" in field_records else None
    tax = Decimal(str(field_records["tax"]["value"])) if "tax" in field_records else Decimal("0")
    total = Decimal(str(field_records["total"]["value"])) if "total" in field_records else None
    myinvois_uid = field_records.get("myinvois_uid", {}).get("value")

    # Fix #1: printed SST rate extraction -> invoice.tax_rate column + field record
    from app.services.tax_validation import extract_printed_tax_rate, parse_tax_rate_value, validate_invoice_tax_and_math
    tax_rate_val = None
    if manual_overrides and manual_overrides.get("tax_rate") is not None:
        tax_rate_val = parse_tax_rate_value(manual_overrides["tax_rate"])
    elif extracted_data and extracted_data.get("tax_rate") is not None:
        tax_rate_val = parse_tax_rate_value(extracted_data["tax_rate"])
    if tax_rate_val is None:
        tax_rate_val = extract_printed_tax_rate(full_text)
    if sst_val is not None:
        field_records["sst_number"] = {
            "value": str(sst_val), "confidence": Decimal("1.000"), "source": "rule",
            "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": f"SST No: {sst_val}"},
            "validation_status": "validated",
        }
    if tax_rate_val is not None:
        field_records["tax_rate"] = {
            "value": str(tax_rate_val), "confidence": Decimal("1.000"), "source": "rule",
            "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": f"Printed SST rate {(tax_rate_val*Decimal('100')).quantize(Decimal('0.01'))}%"},
            "validation_status": "validated",
        }
    confidences = [f["confidence"] for f in field_records.values()]
    doc_confidence = (sum(confidences) / len(confidences)).quantize(Decimal("0.001")) if confidences else Decimal("0")

    # Determine review queue: low-confidence fields -> extraction review
    review_fields = [
        fname for fname, fdata in field_records.items()
        if fdata["validation_status"] != "validated" or Decimal(str(fdata["confidence"])) < CONFIDENCE_FIELD_FLOOR
    ]
    needs_review = len(review_fields) > 0

    # Task 2: PO-supplier consistency and bank fingerprint checks on extracted context
    linked_supplier = db.query(Supplier).filter(Supplier.id == supplier_id, Supplier.org_id == org_id).first() if supplier_id else None
    bank_acct = extract_bank_account(full_text)
    if manual_overrides and manual_overrides.get("bank_account"):
        import re as _re
        bank_acct = _re.sub(r"\D", "", str(manual_overrides["bank_account"]))

    if has_supplier_evidence or po_id is not None:
        if po_id is None:
            po_reason = (
                f"PO reference '{po_ref_val}' on invoice not found in purchase orders"
                if po_ref_val else "Invoice has no purchase order (PO) number"
            )
            identity_issues.append({
                "type": "missing_po",
                "reason": po_reason,
                "assigned_role": "controller",
                "recommended_resolution": "Link invoice to an existing PO or obtain PO reference from supplier",
            })
        elif po_obj is not None and (supplier_id is not None or supplier_name_val):
            po_sup = db.query(Supplier).filter(Supplier.id == po_obj.supplier_id).first()
            po_sname = po_sup.display_name if po_sup else None
            po_issue = check_po_supplier_consistency(po_obj, supplier_id, supplier_name_val, po_sname)
            # Only add supplier_mismatch for unresolved supplier via identity_issues (avoid duplicate type rows)
            if po_issue:
                # Merge into existing supplier_mismatch or append once (upsert handles dedupe; collect once per type)
                identity_issues.append(po_issue)
        bank_issue = check_bank_detail_change(linked_supplier, bank_acct)
        if bank_issue:
            identity_issues.append(bank_issue)

    # De-duplicate issues by type (keep first/impersonation priority for unknown_supplier)
    dedup_issues: dict[str, dict[str, Any]] = {}
    for iss in identity_issues:
        t = iss["type"]
        if t not in dedup_issues:
            dedup_issues[t] = iss
        elif t == "unknown_supplier" and "impersonation" in iss["reason"] and "impersonation" not in dedup_issues[t]["reason"]:
            dedup_issues[t] = iss
    identity_issues = list(dedup_issues.values())

    # Pre-gate status baseline (avoid compounding gate marks across extraction -> DB gate passes)
    for fdata in field_records.values():
        if fdata.get("source") != "human":
            fdata["validation_status"] = "validated" if Decimal(str(fdata["confidence"])) >= CONFIDENCE_FIELD_FLOOR else "pending_review"

    blocking_supplier_types = {"unknown_supplier", "supplier_mismatch", "bank_detail_change"}
    has_blocking_supplier = any(i["type"] in blocking_supplier_types for i in identity_issues)

    # Task 4: contract terms deviation vs PO payment terms
    has_contract_dev = False
    if po_obj is not None:
        cd_issue = check_contract_deviation(payment_terms_val, due_date, inv_date, po_obj.payment_terms)
        if cd_issue:
            has_contract_dev = True
            identity_issues.append(cd_issue)

    # Stage 2 Task 3: shared extraction gate (applied to merged field_records after human overrides)
    from app.services.extraction_gate import evaluate_extraction_gate

    real_extraction = bool(line_items) or len(full_text.strip()) >= 30
    gate_failed = False
    gate_failures: list[str] = []
    if real_extraction:
        from app.services.jurisdiction import detect_jurisdiction as _detect_jurisdiction
        gate_currency = detect_currency_code_global(full_text) or "MYR"
        gate_jurisdiction = _detect_jurisdiction(
            full_text, currency=gate_currency if gate_currency != "MYR" else None,
            tax_id=sst_val or None, invoice_date=inv_date,
        )
        gate_rates = None
        gate_country = gate_jurisdiction.get("country")
        if gate_country:
            from app.services.tax_packs import valid_rates_for_date, load_pack
            gate_rates = valid_rates_for_date(
                load_pack(gate_country), inv_date,
                doc_text=full_text,
            )
        elif gate_currency != "MYR":
            # Unknown foreign regime: force review through the global tax
            # validator, but never misclassify it as Malaysian SST.
            gate_rates = []
        po_exists_flag: Optional[bool] = None
        po_sup_match_flag: Optional[bool] = None
        if db is not None and org_id is not None:
            po_exists_flag = po_obj is not None
            if po_obj is not None:
                po_sup_match_flag = (supplier_id is not None and po_obj.supplier_id == supplier_id)
            elif "po_number" in field_records:
                po_exists_flag = False
        g_passed, g_failures, g_review_fields = evaluate_extraction_gate(
            field_records, line_items, ext.source_type,
            po_exists=po_exists_flag, po_supplier_match=po_sup_match_flag,
            allowed_tax_rates=gate_rates, tax_country=gate_country,
        )
        for fname in g_review_fields:
            if fname in field_records and field_records[fname].get("source") != "human":
                field_records[fname]["validation_status"] = "pending_review"
        gate_failed = not g_passed
        gate_failures = g_failures

    # Recompute review_fields after gate status updates
    review_fields = [
        fname for fname, fdata in field_records.items()
        if fdata["validation_status"] != "validated" or Decimal(str(fdata["confidence"])) < CONFIDENCE_FIELD_FLOOR
    ]
    needs_review = len(review_fields) > 0 or gate_failed

    # Stage 3 Part A: detect jurisdiction (stored with confidence & evidence on Invoice) and currency
    from app.services.jurisdiction import detect_jurisdiction as _detect_jurisdiction
    from app.services.tax_engine import validate_invoice_global

    detected_ccy_raw = detect_currency_code_global(full_text)
    currency_val = detected_ccy_raw or "MYR"
    if currency_val != "MYR":
        field_records.setdefault("currency", {
            "value": currency_val, "confidence": Decimal("1.000"), "source": "rule",
            "evidence": {"page": 1, "norm_bbox": None, "bbox": None, "text": currency_val},
            "validation_status": "validated",
        })
    j_det = _detect_jurisdiction(full_text, currency=currency_val if currency_val != "MYR" else None, tax_id=sst_val or None, invoice_date=inv_date)

    # Tax validation — MY goes through MY pack-backed Stage 2 rules unchanged; non-MY uses global pack engine
    has_incorrect_tax = False
    incorrect_tax_reason = ""
    tax_regime_review_needed = False
    non_my_tax_flag = False
    is_my_invoice_tax = (
        j_det["country"] == "MY"
        or (
            j_det["country"] is None
            and (
                detected_ccy_raw == "MYR"
                or bool(re.search(r"\bRM\s*[\d.]", full_text or "", re.I))
                or bool(sst_val)
            )
        )
    )

    li_dicts = [
        {"line_no": i + 1, "description": l.get("description"), "qty": l.get("qty"), "uom": l.get("uom"), "unit_price": l.get("unit_price"), "amount": l.get("amount")}
        for i, l in enumerate(line_items)
    ]

    if is_my_invoice_tax:
        if line_items and subtotal is not None and total is not None:
            tv = validate_invoice_tax_and_math(
                {"subtotal": subtotal, "tax": tax, "total": total, "freight": Decimal("0"), "tax_rate": tax_rate_val},
                li_dicts, printed_tax_rate=tax_rate_val, doc_text=full_text,
            )
            tax_issues = [i for i in tv["issues"] if i["type"] == "incorrect_tax"]
            if tax_issues:
                has_incorrect_tax = True
                incorrect_tax_reason = "Incorrect tax: " + "; ".join(i["detail"] for i in tax_issues)
                identity_issues.append({
                    "type": "incorrect_tax",
                    "reason": incorrect_tax_reason,
                    "assigned_role": "manager",
                    "recommended_resolution": "Verify printed SST rate and tax amount with supplier; obtain corrected invoice before matching",
                })
    else:
        if real_extraction and (subtotal is not None or tax or total is not None):
            g_res = validate_invoice_global(
                {"subtotal": subtotal, "tax": tax, "total": total, "freight": Decimal("0"), "tax_rate": tax_rate_val, "currency": currency_val},
                li_dicts, currency=currency_val, tax_id=sst_val or None, invoice_date=inv_date,
                doc_text=full_text, printed_tax_rate=tax_rate_val,
            )
            if g_res["verdict"] == "flag":
                tax_bad = [i for i in g_res["issues"] if i["type"] in ("incorrect_tax", "tax_id_format_invalid")]
                if tax_bad:
                    has_incorrect_tax = True
                    non_my_tax_flag = True
                    incorrect_tax_reason = f"Incorrect tax ({g_res['country']} / {currency_val}): " + "; ".join(i["detail"] for i in tax_bad[:6])
                    identity_issues.append({
                        "type": "incorrect_tax",
                        "reason": incorrect_tax_reason,
                        "assigned_role": "manager",
                        "recommended_resolution": f"Verify {g_res['country']} tax rate/regime and tax amount with supplier",
                    })
            elif g_res["verdict"] == "review":
                tax_regime_review_needed = True
                gate_failures.append(f"tax regime not verified (jurisdiction unknown or low confidence, score {j_det.get('confidence')})")
                gate_failed = True

    if has_blocking_supplier or has_contract_dev:
        inv_status_init = "exception"
    elif non_my_tax_flag:
        inv_status_init = "exception"
    elif needs_review or gate_failed or tax_regime_review_needed:
        inv_status_init = "extraction_review"
    elif has_incorrect_tax:
        inv_status_init = "exception"
    else:
        inv_status_init = "received"

    invoice = Invoice(
        org_id=org_id,
        document_id=document_id,
        supplier_id=supplier_id,
        po_id=po_id,
        invoice_number=str(inv_number),
        invoice_number_norm=normalize_invoice_number(str(inv_number)),
        invoice_date=inv_date,
        due_date=due_date,
        payment_terms=payment_terms_val,
        myinvois_uid=myinvois_uid,
        currency=currency_val,
        subtotal=subtotal,
        tax=tax,
        tax_rate=tax_rate_val,
        freight=Decimal("0"),
        total=total,
        status=inv_status_init,
        doc_confidence=doc_confidence,
        gate_passed=False,  # Never auto-approved
        duplicate_of=None,
        touchless=False,
        human_touches=0,
        tax_country=j_det.get("country"),
        jurisdiction_confidence=j_det.get("confidence_decimal"),
        jurisdiction_evidence=json.dumps(j_det.get("evidence", []), ensure_ascii=False),
    )
    db.add(invoice)
    db.flush()
    db.refresh(invoice)

    # Add lines with PO line auto-linking (SKU / description overlap / positional match)
    po_lines_for_auto = []
    if po_id:
        po_lines_for_auto = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.po_id == po_id).order_by(PurchaseOrderLine.line_no).all()

    from app.services.table_extraction import enrich_line_items_columns
    if getattr(ext, "document_read", None) is not None:
        line_items = enrich_line_items_columns(ext.document_read, line_items)

    for line_no, line_data in enumerate(line_items, start=1):
        linked_po_line_id = None
        desc = (line_data.get("description") or "").lower()
        sku = line_data.get("sku") or ""
        if po_lines_for_auto:
            for pl in po_lines_for_auto:
                if sku and pl.sku and pl.sku.lower() == sku.lower():
                    linked_po_line_id = pl.id
                    break
            if not linked_po_line_id:
                best_pl = None
                best_sim = Decimal("0")
                desc_tokens = set(re.findall(r"[a-z0-9]{2,}", desc))
                for pl in po_lines_for_auto:
                    pl_tokens = set(re.findall(r"[a-z0-9]{2,}", pl.description.lower()))
                    if desc_tokens and pl_tokens:
                        sim = Decimal(len(desc_tokens & pl_tokens)) / Decimal(len(desc_tokens | pl_tokens))
                        if sim > best_sim:
                            best_sim = sim
                            best_pl = pl
                if best_pl is not None and best_sim >= Decimal("0.25"):
                    linked_po_line_id = best_pl.id
                elif len(po_lines_for_auto) == 1:
                    linked_po_line_id = po_lines_for_auto[0].id
                elif len(po_lines_for_auto) == len(line_items):
                    linked_po_line_id = po_lines_for_auto[line_no - 1].id

        line = InvoiceLine(
            invoice_id=invoice.id,
            line_no=line_no,
            description=str(line_data.get("description", "Item"))[:500],
            sku=line_data.get("sku"),
            qty=Decimal(str(line_data["qty"])),
            uom=line_data.get("uom") or "pieces",
            unit_price=Decimal(str(line_data["unit_price"])),
            amount=Decimal(str(line_data["amount"])),
            po_line_id=linked_po_line_id,
            hs_code=line_data.get("hs_code"),
            discount_pct=_optional_decimal(line_data.get("discount_pct")),
            tax_rate=_optional_decimal(line_data.get("tax_rate")),
            batch=line_data.get("batch"),
        )
        db.add(line)

    # Store per-field evidence, measured/derived confidence, validation status
    for field_name, fdata in field_records.items():
        fld = InvoiceField(
            invoice_id=invoice.id,
            field=field_name,
            value=fdata["value"],
            confidence=fdata["confidence"],
            raw_confidence=fdata["confidence"],
            bbox=json.dumps(fdata["evidence"], default=str) if fdata["evidence"] else None,
            source=fdata["source"],
            version=1,
            set_by=None,
            validation_status=fdata["validation_status"],
        )
        db.add(fld)

    db.flush()

    # Persist supplier/PO/bank control exceptions (idempotent per type)
    from app.services.exception_helpers import upsert_open_exception
    from app.services.matching import check_duplicate_invoice

    # Stage 3 Part B: capture-everything entities persisted alongside core fields
    persist_invoice_entities(db, org_id=org_id, invoice_id=invoice.id, document=doc, ext=ext, field_records=field_records, line_items=line_items)

    if gate_failed and gate_failures:
        upsert_open_exception(
            db, org_id, invoice.id, "extraction_uncertainty",
            "Extraction review required — failed check(s): " + "; ".join(gate_failures),
            amount_at_risk=total if total is not None else Decimal("0"),
            assigned_role="controller",
            recommended_resolution="Review highlighted fields against source document; confirm or correct each before matching",
        )
        if invoice.status != "exception":
            invoice.status = "extraction_review"

    for iss in identity_issues:
        upsert_open_exception(
            db, org_id, invoice.id, iss["type"], iss["reason"],
            amount_at_risk=total if total is not None else Decimal("0"),
            assigned_role=iss.get("assigned_role") or "controller",
            recommended_resolution=iss.get("recommended_resolution"),
        )

    # Duplicate invoice check at creation time (so batch upload & single upload both catch duplicates)
    dup = check_duplicate_invoice(db=db, invoice=invoice, actor_id=actor_id)
    if dup["hard_block"]:
        invoice.duplicate_of = UUID(dup["best_match_id"])
        upsert_open_exception(
            db, org_id, invoice.id, "duplicate_invoice",
            f"Duplicate of invoice {dup['best_match_number']} (same supplier and invoice number)",
            amount_at_risk=total if total is not None else Decimal("0"),
            assigned_role="controller",
            recommended_resolution="Reject duplicate or have controller/admin mark 'not_duplicate' with comment",
        )
        if invoice.status not in ("paid", "rejected"):
            invoice.status = "exception"

    db.flush()

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="invoice.extracted",
        entity_type="invoice",
        entity_id=str(invoice.id),
        before=None,
        after={
            "invoice_number": invoice.invoice_number,
            "total": str(total) if total is not None else None,
            "supplier_id": str(supplier_id) if supplier_id else None,
            "po_id": str(po_id) if po_id else None,
            "doc_confidence": str(doc_confidence),
            "status": invoice.status,
            "low_conf_fields": review_fields,
            "extraction_provider": extraction_source,
            "used_llm_fallback": ext.used_llm_fallback,
            "used_supplier_memory": ext.used_supplier_memory,
        },
        reason="Invoice fields extracted from document",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(invoice)
    return invoice


def apply_record_control_checks(db: Session, invoice: Invoice, actor_id: Optional[UUID] = None, include_missing: bool = True) -> None:
    """Re-verify supplier/PO/bank/duplicate controls on stored invoice record.

    Used before matching (/process, batch jobs, include_missing=True) and before approval
    (include_missing=False: only active mismatches & duplicates, never minting new missing checks).
    """
    from app.services.exception_helpers import upsert_open_exception, get_unresolved_exceptions
    from app.services.matching import check_duplicate_invoice

    if invoice.status in ("paid", "rejected"):
        return

    # Duplicate check (idempotent via upsert) — only later-received invoices can be duplicates of earlier ones
    dup = check_duplicate_invoice(db=db, invoice=invoice, actor_id=actor_id)
    if dup["hard_block"]:
        invoice.duplicate_of = UUID(dup["best_match_id"])
        upsert_open_exception(
            db, invoice.org_id, invoice.id, "duplicate_invoice",
            f"Duplicate of invoice {dup['best_match_number']} (same supplier and invoice number)",
            amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
            recommended_resolution="Reject duplicate or have controller/admin mark 'not_duplicate' with comment",
        )
    elif invoice.duplicate_of is not None:
        # Clear stale duplicate_of pointer (e.g. stamped against a later copy that was since rejected),
        # unless an unresolved duplicate_invoice exception is still open on this invoice.
        has_open_dup_exc = (
            db.query(ExceptionRecord)
            .filter(
                ExceptionRecord.invoice_id == invoice.id,
                ExceptionRecord.type == "duplicate_invoice",
                ExceptionRecord.status.notin_(("resolved", "rejected")),
            )
            .count() > 0
        )
        if not has_open_dup_exc:
            invoice.duplicate_of = None

    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == invoice.po_id, PurchaseOrder.org_id == invoice.org_id).first() if invoice.po_id else None
    sup = db.query(Supplier).filter(Supplier.id == invoice.supplier_id, Supplier.org_id == invoice.org_id).first() if invoice.supplier_id else None

    # Active PO-supplier mismatch & terms contract deviation apply on both process and approve paths
    if po is not None and sup is not None and po.supplier_id != sup.id:
        po_sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).first()
        po_sname = po_sup.display_name if po_sup else str(po.supplier_id)
        upsert_open_exception(
            db, invoice.org_id, invoice.id, "supplier_mismatch",
            f"PO {po.po_number} belongs to a different supplier ({po_sname}) than the invoice supplier ({sup.display_name})",
            amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
            recommended_resolution="Correct PO link or verify invoice with supplier",
        )
    if po is not None:
        from app.services.payment_terms import check_contract_deviation
        cd = check_contract_deviation(invoice.payment_terms, invoice.due_date, invoice.invoice_date, po.payment_terms)
        if cd:
            upsert_open_exception(
                db, invoice.org_id, invoice.id, cd["type"], cd["reason"],
                amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role=cd["assigned_role"],
                recommended_resolution=cd["recommended_resolution"],
            )

    # Tax check (incorrect_tax) on both /process and /approve when structured lines & subtotal exist
    db_lines = db.query(InvoiceLine).filter(InvoiceLine.invoice_id == invoice.id).all()
    is_my_inv = (invoice.currency in (None, "MYR") and (getattr(invoice, "tax_country", None) in (None, "MY"))) or (getattr(invoice, "tax_country", None) == "MY" and invoice.currency == "MYR")
    tax_issues: list = []
    if is_my_inv and db_lines and invoice.subtotal is not None and invoice.total is not None:
        from app.services.tax_validation import validate_invoice_tax_and_math
        doc_text_saved = None
        if invoice.tax_rate is None:
            doc_text_saved = db.query(Document.ocr_text).filter(Document.id == invoice.document_id).scalar()
        tv = validate_invoice_tax_and_math(invoice, db_lines, doc_text=doc_text_saved or None)
        tax_issues = [i for i in tv["issues"] if i["type"] == "incorrect_tax"]
    elif not is_my_inv and (invoice.subtotal is not None or invoice.tax):
        from app.services.tax_engine import validate_invoice_global
        doc_text_saved = db.query(Document.ocr_text).filter(Document.id == invoice.document_id).scalar()
        g_res = validate_invoice_global(invoice, db_lines, doc_text=doc_text_saved or None, currency=invoice.currency, invoice_date=invoice.invoice_date)
        tax_issues = [i for i in g_res["issues"] if i["type"] in ("incorrect_tax", "tax_id_format_invalid")] if g_res["verdict"] == "flag" else []
    if tax_issues:
        if tax_issues:
            upsert_open_exception(
                db, invoice.org_id, invoice.id, "incorrect_tax",
                "Incorrect tax: " + "; ".join(i["detail"] for i in tax_issues),
                amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="manager",
                recommended_resolution="Verify tax rate and recalculate invoice total with supplier",
            )

    if not include_missing:
        db.flush()
        return

    if invoice.supplier_id is None:
        # Only create unknown_supplier if none exists — never overwrite specific impersonation reason
        upsert_open_exception(
            db, invoice.org_id, invoice.id, "unknown_supplier",
            "Invoice supplier is not linked/verified against supplier master data",
            amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
            recommended_resolution="Confirm supplier identity via supplier master before matching/approving",
            overwrite_reason=False,
        )
    if po is None:
        upsert_open_exception(
            db, invoice.org_id, invoice.id, "missing_po",
            "Invoice has no linked purchase order (PO number missing or not found)",
            amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
            recommended_resolution="Link to an existing PO before approving",
        )
    elif sup is not None and po.supplier_id != sup.id:
        po_sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).first()
        po_sname = po_sup.display_name if po_sup else str(po.supplier_id)
        upsert_open_exception(
            db, invoice.org_id, invoice.id, "supplier_mismatch",
            f"PO {po.po_number} belongs to a different supplier ({po_sname}) than the invoice supplier ({sup.display_name})",
            amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
            recommended_resolution="Correct PO link or verify invoice with supplier",
        )
    db.flush()


def sync_control_status_before_match(db: Session, invoice: Invoice) -> Optional[str]:
    """Return target status if invoice is blocked from matching ('exception' or 'extraction_review'), else None."""
    from app.services.exception_helpers import get_unresolved_exceptions

    unresolved = get_unresolved_exceptions(db, invoice.id)
    non_extraction_open = [e for e in unresolved if e.type != "extraction_uncertainty"]
    extraction_open = [e for e in unresolved if e.type == "extraction_uncertainty"]

    latest_fields: dict[str, InvoiceField] = {}
    for pf in sorted(db.query(InvoiceField).filter(InvoiceField.invoice_id == invoice.id).all(), key=lambda x: (x.field, x.version)):
        latest_fields[pf.field] = pf
    has_pending = any(
        pf.validation_status == "pending_review"
        and pf.source != "human"
        and not (pf.field == "tax" and Decimal(str(pf.value or "0")) == Decimal("0"))
        for pf in latest_fields.values()
    )

    if non_extraction_open:
        invoice.status = "exception"
        db.commit()
        return "exception"
    if extraction_open or has_pending:
        invoice.status = "extraction_review"
        db.commit()
        return "extraction_review"
    return None


def correct_invoice_field(
    db: Session,
    invoice_id: UUID,
    field_name: str,
    new_value: Any,
    actor_id: UUID,
) -> InvoiceField:
    """Manual correction of an extracted field + learns supplier layout memory."""
    from app.services.field_parser import learn_from_correction

    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise ValueError("Invoice not found")

    existing = (
        db.query(InvoiceField)
        .filter(InvoiceField.invoice_id == invoice_id, InvoiceField.field == field_name)
        .order_by(InvoiceField.version.desc())
        .first()
    )

    supplier_id_before = invoice.supplier_id

    # Grab evidence block text BEFORE overwriting
    evidence_text = None
    if existing and existing.bbox:
        try:
            ev_obj = json.loads(existing.bbox)
            evidence_text = ev_obj.get("text") if isinstance(ev_obj, dict) else None
        except Exception:
            evidence_text = None

    version = (existing.version + 1) if existing else 1
    field = InvoiceField(
        invoice_id=invoice_id,
        field=field_name,
        value=str(new_value),
        confidence=Decimal("1.000"),
        raw_confidence=existing.confidence if existing else None,
        bbox=json.dumps({"page": 1, "norm_bbox": None, "bbox": None, "text": str(new_value), "source": "human"}),
        source="human",
        version=version,
        set_by=actor_id,
        validation_status="validated",
    )
    db.add(field)
    db.flush()

    field_map = {
        "invoice_number": "invoice_number",
        "invoice_date": "invoice_date",
        "due_date": "due_date",
        "total": "total",
        "tax": "tax",
        "subtotal": "subtotal",
        "myinvois_uid": "myinvois_uid",
        "payment_terms": "payment_terms",
        "tax_rate": "tax_rate",
    }
    if field_name in field_map:
        val_to_set = new_value
        if field_name in ("invoice_date", "due_date") and isinstance(new_value, str):
            val_to_set = date.fromisoformat(new_value)
        elif field_name in ("total", "tax", "subtotal"):
            val_to_set = Decimal(str(new_value))
        elif field_name == "tax_rate":
            from app.services.tax_validation import parse_tax_rate_value
            val_to_set = parse_tax_rate_value(new_value)
        setattr(invoice, field_map[field_name], val_to_set)
        if field_name == "invoice_number":
            invoice.invoice_number_norm = normalize_invoice_number(str(new_value))

    # Item 2: editing supplier_name NEVER changes invoice.supplier_id on its own.
    # Instead re-run supplier identity check and upsert open supplier exceptions (never close existing ones).
    if field_name == "supplier_name":
        from app.services.supplier_identity import resolve_supplier_identity, check_po_supplier_consistency
        from app.services.exception_helpers import upsert_open_exception

        sst_f = (
            db.query(InvoiceField)
            .filter(InvoiceField.invoice_id == invoice_id, InvoiceField.field == "sst_number")
            .order_by(InvoiceField.version.desc())
            .first()
        )
        stored_sst = sst_f.value if sst_f else None
        resolution = resolve_supplier_identity(
            db, invoice.org_id, supplier_name=str(new_value), sst_value=stored_sst, full_text="",
        )
        edit_issues = [i for i in resolution["issues"] if i["type"] in ("unknown_supplier", "supplier_mismatch")]
        # Keep supplier_id unchanged; verify PO supplier consistency against current supplier_id too
        po_obj = db.query(PurchaseOrder).filter(PurchaseOrder.id == invoice.po_id).first() if invoice.po_id else None
        if po_obj is not None and (invoice.supplier_id is not None or str(new_value).strip()):
            po_sup = db.query(Supplier).filter(Supplier.id == po_obj.supplier_id).first()
            po_iss = check_po_supplier_consistency(po_obj, invoice.supplier_id, str(new_value), po_sup.display_name if po_sup else None)
            if po_iss:
                edit_issues.append(po_iss)

        seen_types: set[str] = set()
        for iss in edit_issues:
            if iss["type"] not in seen_types:
                seen_types.add(iss["type"])
                upsert_open_exception(
                    db, invoice.org_id, invoice.id, iss["type"], iss["reason"],
                    amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
                    recommended_resolution=iss.get("recommended_resolution"),
                )

    # Learn supplier layout memory from correction
    learned = learn_from_correction(
        db, invoice.org_id, invoice.supplier_id, field_name, str(new_value), evidence_text
    )

    # Re-evaluate extraction review status & gate after human correction
    from app.services.extraction_gate import evaluate_extraction_gate
    from app.services.exception_helpers import get_unresolved_exceptions, upsert_open_exception

    all_fields = db.query(InvoiceField).filter(InvoiceField.invoice_id == invoice_id).all()
    latest_fields: dict[str, InvoiceField] = {}
    for pf in sorted(all_fields, key=lambda x: (x.field, x.version)):
        latest_fields[pf.field] = pf
    has_pending = any(
        pf.validation_status == "pending_review"
        and pf.source != "human"
        and not (
            pf.field == "tax"
            and Decimal(str(pf.value or "0")) == Decimal("0")
        )
        for pf in latest_fields.values()
    )

    open_unc = (
        db.query(ExceptionRecord)
        .filter(
            ExceptionRecord.invoice_id == invoice_id,
            ExceptionRecord.type == "extraction_uncertainty",
            ExceptionRecord.status.notin_(("resolved", "rejected")),
        )
        .all()
    )

    if invoice.status == "extraction_review" or open_unc:
        db_lines = db.query(InvoiceLine).filter(InvoiceLine.invoice_id == invoice_id).all()
        li_list = [{"qty": l.qty, "unit_price": l.unit_price, "amount": l.amount} for l in db_lines]
        po_obj = db.query(PurchaseOrder).filter(PurchaseOrder.id == invoice.po_id).first() if invoice.po_id else None
        po_exists_flag = (po_obj is not None) if invoice.po_id else None
        po_sup_flag = (po_obj.supplier_id == invoice.supplier_id) if (po_obj is not None and invoice.supplier_id is not None) else (False if po_obj is not None else None)
        # Once human has corrected fields, evaluate pure checks (UID OCR review flag only enforced before review)
        g_passed, g_failures, _ = evaluate_extraction_gate(
            latest_fields, li_list, "digital_pdf", po_exists=po_exists_flag, po_supplier_match=po_sup_flag,
        )
        if g_passed and not has_pending:
            now_utc = datetime.now(timezone.utc)
            for e in open_unc:
                e.status = "resolved"
                e.resolved_at = now_utc
                db.add(e)
            remaining_open = [e for e in get_unresolved_exceptions(db, invoice.id) if e.type != "extraction_uncertainty"]
            invoice.status = "exception" if remaining_open else "received"
        else:
            if not has_pending or not g_passed:
                reason_txt = (
                    "Extraction review required — failed check(s): " + "; ".join(g_failures)
                    if g_failures else
                    "Extraction review required — fields still pending_review: " +
                    ", ".join(f for f, p in latest_fields.items() if p.validation_status == "pending_review")
                )
                upsert_open_exception(
                    db, invoice.org_id, invoice.id, "extraction_uncertainty", reason_txt,
                    amount_at_risk=Decimal(str(invoice.total or 0)), assigned_role="controller",
                    recommended_resolution="Continue reviewing highlighted fields until all checks pass",
                )
            if invoice.status != "exception":
                invoice.status = "extraction_review"

    # Item 2: keep invoice in exception while any non-extraction supplier/control exception remains open
    from app.services.exception_helpers import get_unresolved_exceptions as _get_unres
    unresolved_now = _get_unres(db, invoice.id)
    non_extraction_now = [e for e in unresolved_now if e.type != "extraction_uncertainty"]
    if non_extraction_now and invoice.status not in ("paid", "rejected"):
        invoice.status = "exception"

    # Audit — always include printed value verbatim in structured after + reason
    prev_hash = get_last_audit_hash(db, invoice.org_id)
    create_audit_entry(
        db=db,
        org_id=invoice.org_id,
        actor_type="user",
        actor_id=str(actor_id),
        action="invoice.field_corrected",
        entity_type="invoice",
        entity_id=str(invoice_id),
        before=existing.value if existing else None,
        after={
            "field": field_name,
            "value": str(new_value),
            "printed_value": str(new_value),
            "supplier_id_before": str(supplier_id_before) if supplier_id_before else None,
            "supplier_id_after": str(invoice.supplier_id) if invoice.supplier_id else None,
        },
        reason=f"Manual correction of field '{field_name}' — printed value: {str(new_value)}" + ("; supplier memory updated" if learned else ""),
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(field)
    return field
