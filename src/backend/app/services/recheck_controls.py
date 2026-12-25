"""One-off re-check of supplier, tax, duplicate and gate controls on non-paid/non-rejected invoices.

Stage 2 fix #4:
  - Re-runs the four control groups on every Invoice with status NOT IN ('paid', 'rejected').
  - Never modifies paid or rejected invoices.
  - Invoices that fail (still have unresolved exceptions in those 4 groups after checks) are
    moved to 'exception' (or 'extraction_review' for pure gate-only failure) and have their PO
    quantities reverted: PurchaseOrderLine.qty_invoiced_cumulative is recomputed from
    non-rejected, non-failing invoices only (paid invoices included, failing excluded).
  - Cached received/accepted/rejected cumulative columns are reconciled from GRN & inspection truth.
  - All changes are audit-logged (hash-chained) and returned in a JSON-serialisable summary.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionRecord
from app.models.goods_receipt import GoodsReceiptLine, QualityInspection
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.document_blocks import read_digital_pdf_blocks, read_ocr_blocks_rapidocr
from app.services.exception_helpers import get_unresolved_exceptions, upsert_open_exception
from app.services.extraction_gate import evaluate_extraction_gate
from app.services.supplier_identity import resolve_supplier_identity
from app.services.tax_validation import extract_printed_tax_rate, validate_invoice_tax_and_math
from app.services.invoice_status import set_invoice_status  # noqa: F401

GROUP_SUPPLIER = "supplier"
GROUP_TAX = "tax"
GROUP_DUPLICATE = "duplicate"
GROUP_GATE = "gate"

GROUP_TYPES = {
    GROUP_SUPPLIER: {"unknown_supplier", "supplier_mismatch", "missing_po", "bank_detail_change"},
    GROUP_TAX: {"incorrect_tax", "contract_deviation"},
    GROUP_DUPLICATE: {"duplicate_invoice"},
    GROUP_GATE: {"extraction_uncertainty"},
}


def _q3(d: Decimal) -> Decimal:
    return Decimal(str(d or 0)).quantize(Decimal("0.001"))


_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _resolve_doc_file(storage_path: Optional[str]) -> Optional[Path]:
    if not storage_path:
        return None
    p = Path(storage_path)
    candidates = [p] if p.is_absolute() else [_BACKEND_DIR / storage_path, Path.cwd() / storage_path, p]
    for c in candidates:
        if c.exists() and c.is_file():
            return c.resolve()
    return None


def _load_doc_text_for_recheck(db: Session, inv: Invoice) -> tuple[str, str]:
    """Re-read document text for tax re-check: PDF text layer -> saved OCR text -> fresh OCR (saved).

    Returns (text, text_source). Never raises on missing/corrupt files — falls back to saved text.
    """
    doc = db.query(Document).filter(Document.id == inv.document_id).first()
    if doc is None:
        return "", "unavailable"

    raw_sp = doc.storage_path or ""
    is_image = (doc.mime or "").startswith("image/") or raw_sp.lower().endswith((".png", ".jpg", ".jpeg"))
    file_path = _resolve_doc_file(raw_sp)

    # 1. Native PDF text layer when substantial
    if not is_image and file_path is not None:
        try:
            dig = read_digital_pdf_blocks(str(file_path))
            t = dig.full_text or ""
            if len(t.strip()) >= 30:
                if not (doc.ocr_text or "").strip():
                    doc.ocr_text = t
                return t, "text_layer"
        except Exception:
            pass

    # 2. Saved OCR text (never re-run OCR when text already stored)
    if (doc.ocr_text or "").strip():
        return doc.ocr_text, "saved_ocr_text"

    # 3. Fresh OCR fallback on stored scan/image — persist result on Document.ocr_text
    if file_path is not None:
        try:
            from app.services.invoice_pipeline import _get_rapid_engine
            ocr_doc = read_ocr_blocks_rapidocr(str(file_path), doc.mime or "application/pdf", engine=_get_rapid_engine())
            t = ocr_doc.full_text or ""
            if t.strip():
                doc.ocr_text = t
                return t, "ocr"
        except Exception:
            pass

    return "", "unavailable"


def _store_printed_tax_rate(db: Session, inv: Invoice, latest_fields: dict[str, InvoiceField], printed_rate: Decimal) -> None:
    """Persist printed tax rate on invoice column and tax_rate InvoiceField (without clobbering human edits)."""
    inv.tax_rate = printed_rate
    val_str = str(printed_rate)
    existing = latest_fields.get("tax_rate")
    if existing is not None:
        if existing.source != "human":
            existing.value = val_str
            existing.confidence = Decimal("1.000")
            existing.raw_confidence = Decimal("1.000")
            if existing.validation_status == "pending":
                existing.validation_status = "validated"
    else:
        max_v = db.query(func.max(InvoiceField.version)).filter(
            InvoiceField.invoice_id == inv.id, InvoiceField.field == "tax_rate",
        ).scalar() or 0
        db.add(InvoiceField(
            invoice_id=inv.id, field="tax_rate", value=val_str,
            confidence=Decimal("1.000"), raw_confidence=Decimal("1.000"),
            source="rule", version=max_v + 1, validation_status="validated",
        ))


def run_controls_recheck(db: Session, actor_id=None) -> dict[str, Any]:
    """Execute re-check on all non-paid/non-rejected invoices and revert PO quantities on failure."""
    from app.services.matching import (
        check_duplicate_invoice, get_cumulative_accepted_qty, get_cumulative_received_qty,
    )
    from app.services.payment_terms import check_contract_deviation
    from app.services.supplier_identity import check_po_supplier_consistency

    targets = (
        db.query(Invoice)
        .filter(Invoice.status.notin_(("paid", "rejected")))
        .order_by(Invoice.created_at, Invoice.id)
        .all()
    )
    skipped_count = db.query(Invoice).filter(Invoice.status.in_(("paid", "rejected"))).count()

    all_exc_ids_before: set = {r[0] for r in db.query(ExceptionRecord.id).all()}
    per_inv_before_ids: dict[Any, set] = {}
    for inv in targets:
        per_inv_before_ids[inv.id] = {r[0] for r in db.query(ExceptionRecord.id).filter(ExceptionRecord.invoice_id == inv.id).all()}

    details: list[dict[str, Any]] = []
    failed_invoice_ids: list[Any] = []

    for inv in targets:
        before_status = inv.status
        total_dec = Decimal(str(inv.total or 0))
        db_lines = db.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).all()

        # Latest field values map
        latest_fields: dict[str, InvoiceField] = {}
        for pf in sorted(db.query(InvoiceField).filter(InvoiceField.invoice_id == inv.id).all(), key=lambda x: (x.field, x.version)):
            latest_fields[pf.field] = pf

        # --- 1. Supplier checks (identity text + SST re-check, linked supplier & PO supplier consistency) ---
        sup_name_val = latest_fields["supplier_name"].value if "supplier_name" in latest_fields else None
        sst_val = latest_fields["sst_number"].value if "sst_number" in latest_fields else None
        has_identity_context = bool(sup_name_val) or bool(sst_val) or inv.supplier_id is not None or bool(db_lines)
        if has_identity_context and (sup_name_val or sst_val):
            res = resolve_supplier_identity(db, inv.org_id, supplier_name=sup_name_val, sst_value=sst_val)
            for iss in res["issues"]:
                if iss["type"] in ("unknown_supplier", "supplier_mismatch"):
                    upsert_open_exception(
                        db, inv.org_id, inv.id, iss["type"], iss["reason"],
                        amount_at_risk=total_dec, assigned_role="controller",
                        recommended_resolution=iss.get("recommended_resolution"),
                        overwrite_reason=False,
                    )

        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == inv.po_id, PurchaseOrder.org_id == inv.org_id).first() if inv.po_id else None
        if inv.supplier_id is None:
            upsert_open_exception(
                db, inv.org_id, inv.id, "unknown_supplier",
                "Invoice supplier is not linked/verified against supplier master data",
                amount_at_risk=total_dec, assigned_role="controller",
                recommended_resolution="Confirm supplier identity via supplier master before matching/approving",
                overwrite_reason=False,
            )
        if po is None:
            upsert_open_exception(
                db, inv.org_id, inv.id, "missing_po",
                "Invoice has no linked purchase order (PO number missing or not found)",
                amount_at_risk=total_dec, assigned_role="controller",
                recommended_resolution="Link to an existing PO before approving",
                overwrite_reason=False,
            )
        elif inv.supplier_id is not None and po.supplier_id != inv.supplier_id:
            from app.models.supplier import Supplier
            sup_obj = db.query(Supplier).filter_by(id=inv.supplier_id).first()
            po_sup = db.query(Supplier).filter_by(id=po.supplier_id).first()
            upsert_open_exception(
                db, inv.org_id, inv.id, "supplier_mismatch",
                f"PO {po.po_number} belongs to {po_sup.display_name if po_sup else po.supplier_id} but invoice supplier is {sup_obj.display_name if sup_obj else inv.supplier_id}",
                amount_at_risk=total_dec, assigned_role="controller",
                recommended_resolution="Correct PO link or verify supplier identity",
                overwrite_reason=False,
            )

        # --- 2. Tax & terms checks (re-read stored document text for printed-rate check) ---
        doc_text, text_source = _load_doc_text_for_recheck(db, inv)
        printed_rate = extract_printed_tax_rate(doc_text) if doc_text else None
        if printed_rate is not None:
            _store_printed_tax_rate(db, inv, latest_fields, printed_rate)
        is_my_inv = (inv.currency in (None, "MYR") and (inv.tax_country in (None, "MY"))) or (inv.tax_country == "MY" and inv.currency == "MYR")
        if is_my_inv and inv.subtotal is not None and (db_lines or inv.total is not None or doc_text):
            tv = validate_invoice_tax_and_math(
                inv, db_lines,
                printed_tax_rate=printed_rate if printed_rate is not None else inv.tax_rate,
                doc_text=doc_text or None,
            )
            tax_issues = [i for i in tv["issues"] if i["type"] == "incorrect_tax"]
        elif not is_my_inv and (inv.subtotal is not None or inv.tax):
            from app.services.tax_engine import validate_invoice_global
            g_res = validate_invoice_global(
                inv, db_lines, doc_text=doc_text or None, currency=inv.currency,
                invoice_date=inv.invoice_date, printed_tax_rate=printed_rate if printed_rate is not None else inv.tax_rate,
            )
            tax_issues = [i for i in g_res["issues"] if i["type"] in ("incorrect_tax", "tax_id_format_invalid")] if g_res["verdict"] == "flag" else []
            if inv.tax_country is None and g_res.get("country"):
                inv.tax_country = g_res["country"]
                inv.jurisdiction_confidence = Decimal(str(g_res["jurisdiction_confidence"])).quantize(Decimal("0.0001"))
                inv.jurisdiction_evidence = json.dumps(g_res.get("jurisdiction_evidence", []), ensure_ascii=False)
        if tax_issues:
            upsert_open_exception(
                db, inv.org_id, inv.id, "incorrect_tax",
                "Incorrect tax: " + "; ".join(i["detail"] for i in tax_issues),
                amount_at_risk=total_dec, assigned_role="manager",
                recommended_resolution="Verify printed SST rate, service tax applicability and tax amount with supplier",
            )
        if po is not None:
            cd = check_contract_deviation(inv.payment_terms, inv.due_date, inv.invoice_date, po.payment_terms)
            if cd:
                upsert_open_exception(
                    db, inv.org_id, inv.id, cd["type"], cd["reason"],
                    amount_at_risk=total_dec, assigned_role=cd["assigned_role"],
                    recommended_resolution=cd["recommended_resolution"],
                )

        # --- 3. Duplicate check ---
        dup = check_duplicate_invoice(db=db, invoice=inv, actor_id=actor_id)
        if dup["hard_block"]:
            inv.duplicate_of = UUID(dup["best_match_id"])
            upsert_open_exception(
                db, inv.org_id, inv.id, "duplicate_invoice",
                f"Duplicate of invoice {dup['best_match_number']} (same supplier and invoice number)",
                amount_at_risk=total_dec, assigned_role="controller",
                recommended_resolution="Reject duplicate or have controller/admin mark 'not_duplicate' with comment",
                overwrite_reason=False,
            )

        # --- 4. Extraction gate check ---
        gate_fields: dict[str, dict[str, Any]] = {}
        for fname, pf in latest_fields.items():
            gate_fields[fname] = {
                "value": pf.value, "confidence": Decimal(str(pf.confidence or 0)),
                "validation_status": pf.validation_status, "source": pf.source,
            }

        # Fallback to stored invoice ORM columns for fields without an InvoiceField record
        # (DB-created/seeded invoices) — tagged source='db_column' so OCR confidence rule is not faked.
        linked_sup_obj = None
        if inv.supplier_id is not None:
            from app.models.supplier import Supplier
            linked_sup_obj = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first()
        col_fallbacks = {
            "subtotal": inv.subtotal, "tax": inv.tax, "total": inv.total,
            "invoice_number": inv.invoice_number,
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "po_number": po.po_number if po else (latest_fields["po_number"].value if "po_number" in latest_fields else None),
            "supplier_name": linked_sup_obj.display_name if linked_sup_obj else None,
        }
        for col_name, col_val in col_fallbacks.items():
            if col_name not in gate_fields and col_val is not None:
                gate_fields[col_name] = {
                    "value": str(col_val), "confidence": Decimal("1.000"),
                    "validation_status": "validated", "source": "db_column",
                }
        # For money/date fields that DO have InvoiceField rows, prefer current invoice column value if set
        for col_name in ("subtotal", "tax", "total"):
            if col_name in gate_fields and col_fallbacks[col_name] is not None and gate_fields[col_name].get("source") != "human":
                gate_fields[col_name]["value"] = col_fallbacks[col_name]

        # PO lookup by explicit po_number when po_id not set on invoice
        po_eff = po
        if po_eff is None and "po_number" in gate_fields and gate_fields["po_number"].get("value"):
            from sqlalchemy import func as _func
            po_str = str(gate_fields["po_number"]["value"]).strip()
            po_eff = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == inv.org_id, PurchaseOrder.po_number == po_str).first()
            if po_eff is None:
                po_eff = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == inv.org_id, _func.upper(PurchaseOrder.po_number) == po_str.upper()).first()

        li_list = [{"qty": l.qty, "unit_price": l.unit_price, "amount": l.amount} for l in db_lines]
        po_exists = (po_eff is not None) if (inv.po_id is not None or "po_number" in gate_fields) else None
        po_sup_match = (po_eff.supplier_id == inv.supplier_id) if (po_eff is not None and inv.supplier_id is not None) else (False if po_eff is not None else None)
        g_passed, g_failures, _ = evaluate_extraction_gate(
            gate_fields, li_list, "digital_pdf", po_exists=po_exists, po_supplier_match=po_sup_match,
        )
        has_pending = any(pf.validation_status == "pending_review" for pf in latest_fields.values())
        if not g_passed or has_pending:
            reasons = list(g_failures)
            if has_pending and not reasons:
                reasons.append("Fields still marked pending_review: " + ", ".join(f for f, p in latest_fields.items() if p.validation_status == "pending_review"))
            upsert_open_exception(
                db, inv.org_id, inv.id, "extraction_uncertainty",
                "Extraction review required — failed check(s): " + "; ".join(reasons),
                amount_at_risk=total_dec, assigned_role="controller",
                recommended_resolution="Review highlighted fields against source document and resolve via exceptions endpoint",
            )

        # Determine failed groups from post-check non-terminal open exceptions
        open_now = get_unresolved_exceptions(db, inv.id)
        open_types_now = {e.type for e in open_now}
        failed_groups = [
            g for g in (GROUP_SUPPLIER, GROUP_TAX, GROUP_DUPLICATE, GROUP_GATE)
            if open_types_now & GROUP_TYPES[g]
        ]
        failed = bool(failed_groups)
        after_status = before_status
        if failed:
            failed_invoice_ids.append(inv.id)
            inv.gate_passed = False
            target_st = "extraction_review" if failed_groups == [GROUP_GATE] else "exception"
            set_invoice_status(inv, target_st)
            after_status = target_st

        after_exc_ids = {r[0] for r in db.query(ExceptionRecord.id).filter(ExceptionRecord.invoice_id == inv.id).all()}
        new_ids_here = after_exc_ids - per_inv_before_ids[inv.id]
        new_types_here = sorted({e.type for e in db.query(ExceptionRecord).filter(ExceptionRecord.id.in_(new_ids_here)).all()}) if new_ids_here else []

        details.append({
            "jurisdiction_country": inv.tax_country,
            "jurisdiction_confidence": str(inv.jurisdiction_confidence) if inv.jurisdiction_confidence is not None else None,
            "invoice_id": str(inv.id),
            "invoice_number": inv.invoice_number,
            "before_status": before_status,
            "after_status": after_status,
            "failed": failed,
            "failed_groups": failed_groups,
            "open_exceptions": sorted(open_types_now),
            "new_exception_types": new_types_here,
            "text_source": text_source,
            "printed_tax_rate": str(printed_rate) if printed_rate is not None else None,
        })

    # --- PO quantity reversion (only PO lines linked from re-checked invoices) ---
    target_ids = [inv.id for inv in targets]
    po_line_ids: set[Any] = set()
    if target_ids:
        rows = db.query(InvoiceLine.po_line_id).filter(InvoiceLine.invoice_id.in_(target_ids), InvoiceLine.po_line_id.is_not(None)).all()
        po_line_ids = {r[0] for r in rows if r[0] is not None}

    po_quantity_changes: list[dict[str, Any]] = []
    by_po: dict[Any, dict[str, Any]] = {}
    excluded_ids = list(failed_invoice_ids)

    for pl_id in po_line_ids:
        pl = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.id == pl_id).first()
        if pl is None:
            continue
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == pl.po_id).first()

        # Recompute qty_invoiced_cumulative excluding failing invoices and rejected/exception/extraction_review invoices
        q_inv = select(func.coalesce(func.sum(InvoiceLine.qty), 0)).select_from(InvoiceLine).join(
            Invoice, InvoiceLine.invoice_id == Invoice.id
        ).where(
            InvoiceLine.po_line_id == pl.id,
            Invoice.status.notin_(("rejected", "exception", "extraction_review")),
        )
        if excluded_ids:
            q_inv = q_inv.where(~Invoice.id.in_(excluded_ids))
        new_invoiced = _q3(Decimal(str(db.execute(q_inv).scalar() or 0)))
        new_received = _q3(get_cumulative_received_qty(db, pl.id))
        new_accepted = _q3(get_cumulative_accepted_qty(db, pl.id))
        rej_raw = db.execute(
            select(func.coalesce(func.sum(QualityInspection.qty_rejected), 0))
            .select_from(QualityInspection)
            .join(GoodsReceiptLine, QualityInspection.grn_line_id == GoodsReceiptLine.id)
            .where(GoodsReceiptLine.po_line_id == pl.id)
        ).scalar()
        new_rejected = _q3(Decimal(str(rej_raw or 0)))

        updates = [
            ("qty_invoiced_cumulative", new_invoiced),
            ("qty_received_cumulative", new_received),
            ("qty_accepted_cumulative", new_accepted),
            ("qty_rejected_cumulative", new_rejected),
        ]
        for fname, new_val in updates:
            old_val = _q3(getattr(pl, fname))
            if old_val != new_val:
                po_quantity_changes.append({
                    "po_number": po.po_number if po else None,
                    "po_id": str(pl.po_id),
                    "po_line_id": str(pl.id),
                    "line_no": pl.line_no,
                    "field": fname,
                    "before": str(old_val),
                    "after": str(new_val),
                })
                setattr(pl, fname, new_val)
                if po is not None:
                    ent = by_po.setdefault(po.id, {"po_number": po.po_number, "org_id": po.org_id, "changes": []})
                    ent["changes"].append({"line_no": pl.line_no, "field": fname, "before": str(old_val), "after": str(new_val)})

    db.flush()
    # Audit log per changed PO
    for po_id, ent in by_po.items():
        prev_hash = get_last_audit_hash(db, ent["org_id"])
        create_audit_entry(
            db=db, org_id=ent["org_id"], actor_type="system",
            actor_id=str(actor_id) if actor_id else "recheck_script",
            action="po.quantities_reverted", entity_type="purchase_order", entity_id=str(po_id),
            before={"po_number": ent["po_number"]}, after={"changes": ent["changes"]},
            reason="Reverted PO quantities after re-check failures on linked invoices",
            prev_hash=prev_hash, hash_value="",
        )

    db.commit()

    new_exc_rows = db.query(ExceptionRecord).filter(~ExceptionRecord.id.in_(all_exc_ids_before)).all() if all_exc_ids_before else db.query(ExceptionRecord).all()
    status_changes = [
        {"invoice_id": d["invoice_id"], "invoice_number": d["invoice_number"], "from": d["before_status"], "to": d["after_status"]}
        for d in details if d["before_status"] != d["after_status"]
    ]
    failed_count = sum(1 for d in details if d["failed"])

    return {
        "scanned_count": len(targets),
        "paid_or_rejected_skipped_count": skipped_count,
        "failed_count": failed_count,
        "passed_count": len(targets) - failed_count,
        "new_exceptions_created_count": len(new_exc_rows),
        "status_changes": status_changes,
        "po_quantity_changes": po_quantity_changes,
        "details": details,
    }
