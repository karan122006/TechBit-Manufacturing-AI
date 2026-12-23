"""Tests for the real invoice reading pipeline (Step 2).

Covers:
  - Digital PDF extraction (pypdfium2 + pdfplumber, no OCR)
  - Evidence grounding (invented values rejected)
  - Derived confidence from OCR score + cross-checks
  - Supplier memory learning from human corrections
  - LLM fallback rejects ungrounded hallucinations
  - Decimal-only money parsing
  - Existing database data survives migrations
"""
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.invoice import Document, Invoice, InvoiceField
from app.models.org import Organization
from app.models.supplier import Supplier
from app.services.documents import correct_invoice_field, create_invoice_from_document, save_uploaded_file
from app.services.field_parser import (
    compute_confidence, parse_decimal, parse_date_str, value_appears_in_text, llm_fill_missing_fields,
)
from app.services.invoice_pipeline import run_invoice_extraction


def _write_invoice_pdf(path: Path, lines: list[str]) -> None:
    c = canvas.Canvas(str(path))
    y = 790
    for line in lines:
        c.setFont("Helvetica", 10)
        c.drawString(45, y, line)
        y -= 22
    c.save()


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = S()
    yield db
    db.close()


def test_digital_pdf_pipeline_extracts_fields_with_bbox_and_confidence(tmp_path):
    pdf = tmp_path / "inv.pdf"
    _write_invoice_pdf(pdf, [
        "Berjaya Parts Sdn Bhd",
        "Invoice No: INV-2026-555",
        "Invoice Date: 2026-11-10",
        "Due Date: 2026-12-10",
        "PO No: PO-2026-99",
        "Description Qty UOM Unit Price Amount",
        "Brake pads 100 pieces 10.00 1000.00",
        "Subtotal: RM 1000.00",
        "SST 6%: RM 60.00",
        "Grand Total: RM 1060.00",
    ])
    res = run_invoice_extraction(str(pdf), "application/pdf", use_llm_fallback=False)
    assert res.source_type == "digital_pdf"
    assert "ocr" not in res.ocr_engine.lower() or "pdf_text_layer" in res.ocr_engine
    assert res.fields["invoice_number"].value == "INV-2026-555"
    assert res.fields["total"].value == Decimal("1060.00")
    assert res.fields["subtotal"].value == Decimal("1000.00")
    assert res.fields["tax"].value == Decimal("60.00")
    assert res.fields["total"].confidence >= Decimal("0.95")
    ev = res.fields["total"].evidence_dict()
    assert ev["page"] == 1 and ev["norm_bbox"] is not None
    assert len(res.line_items) == 1
    assert isinstance(res.line_items[0]["amount"], Decimal)


def test_grounding_rejects_values_not_in_text():
    assert value_appears_in_text("INV-123", "invoice_number", "Invoice No: INV-123") is True
    assert value_appears_in_text("INV-999", "invoice_number", "Invoice No: INV-123") is False
    assert value_appears_in_text("1060.00", "total", "Grand Total: RM 1,060.00") is True
    assert value_appears_in_text("9999.00", "total", "Grand Total: RM 1,060.00") is False
    assert value_appears_in_text("2026-11-10", "invoice_date", "Date: 10/11/2026") is True
    assert value_appears_in_text("2026-12-11", "invoice_date", "Date: 10/11/2026") is False


def test_derived_confidence_uses_ocr_score_and_checks():
    # High OCR + all checks pass -> >= 0.9
    c1 = compute_confidence(0.99, "ocr", [("a", True), ("b", True)])
    assert c1 >= Decimal("0.95")
    # Low OCR score (0.50) drags confidence down even if checks pass
    c2 = compute_confidence(0.50, "ocr", [("a", True), ("b", True)])
    assert c2 == Decimal("0.750")
    # Failed cross-checks drag confidence below review floor
    c3 = compute_confidence(0.99, "ocr", [("subtotal_plus_tax", False), ("lines_ok", False)])
    assert c3 < Decimal("0.75")


def test_llm_fallback_rejects_hallucinated_values(tmp_path, monkeypatch):
    """LLM proposing values not in document text must be rejected."""
    from app.services.field_parser import llm_fill_missing_fields
    from app.services.document_blocks import DocumentRead, TextBlock

    blocks = [TextBlock("Invoice No: INV-REAL-1", 1, [0, 0, 200, 20], [600, 800], 0.95)]
    doc = DocumentRead(blocks=blocks, source_type="image_ocr")

    class FakeResp:
        status_code = 200
        def json(self):
            return {"message": {"content": '{"invoice_number": "INV-FAKE-999", "total": "888888.00", "po_number": "PO-HALLUCINATED"}'}}

    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, *a, **kw): return FakeResp()

    import sys
    from unittest.mock import MagicMock
    monkeypatch.setitem(sys.modules, "httpx2", MagicMock(Client=FakeClient))

    out = llm_fill_missing_fields(doc, {}, ["invoice_number", "total", "po_number"], model="test-model")
    # PO-HALLUCINATED is in dict? 'PO-HALLUCINATED' does NOT appear in block text -> rejected!
    assert "po_number" not in out
    # total 888888.00 not in text -> rejected
    assert "total" not in out


def test_supplier_memory_learns_label_from_correction(db_session, tmp_path):
    """Correcting an unusual label on supplier's invoice 1 improves extraction on invoice 2."""
    org = Organization(slug="mem-org", name="Memory Org")
    db_session.add(org)
    db_session.flush()
    sup = Supplier(org_id=org.id, display_name="Caj Supplier Sdn Bhd", is_active=True)
    db_session.add(sup)
    db_session.commit()

    # Invoice 1 uses unusual label 'Caj Rujukan:' for invoice number
    pdf1 = tmp_path / "inv1.pdf"
    _write_invoice_pdf(pdf1, [
        "Caj Supplier Sdn Bhd",
        "Caj Rujukan: CR-7788",
        "Date: 2026-11-01",
        "Total: RM 250.00",
    ])
    doc_rec1 = save_uploaded_file(db_session, org.id, "inv1.pdf", "application/pdf", pdf1.read_bytes())
    inv1 = create_invoice_from_document(db_session, org.id, doc_rec1.id, manual_overrides={"supplier_name": "Caj Supplier Sdn Bhd"}, use_llm_fallback=False)
    assert inv1.supplier_id == sup.id

    # Simulate OCR block text containing label so memory extracts clean label 'Caj Rujukan'
    from app.services.field_parser import learn_from_correction
    ok = learn_from_correction(db_session, org.id, sup.id, "invoice_number", "CR-7788", "Caj Rujukan: CR-7788")
    assert ok is True
    db_session.commit()

    # Invoice 2 uses same unusual label 'Caj Rujukan:' — memory should extract it deterministically
    pdf2 = tmp_path / "inv2.pdf"
    _write_invoice_pdf(pdf2, [
        "Caj Supplier Sdn Bhd",
        "Caj Rujukan: CR-9999",
        "Date: 2026-11-05",
        "Total: RM 400.00",
    ])
    doc_rec2 = save_uploaded_file(db_session, org.id, "inv2.pdf", "application/pdf", pdf2.read_bytes())
    inv2 = create_invoice_from_document(db_session, org.id, doc_rec2.id, use_llm_fallback=False)
    assert inv2.invoice_number == "CR-9999"


def test_existing_techbit_db_data_survives_migration(tmp_path):
    """Copy existing techbit.db into tmp and verify init_db keeps all existing rows intact."""
    import shutil
    import sqlite3
    real_db = Path(__file__).resolve().parent.parent / "techbit.db"
    if not real_db.exists():
        pytest.skip("techbit.db not present")

    tmp_copy = tmp_path / "copy_techbit.db"
    shutil.copy2(real_db, tmp_copy)

    before_conn = sqlite3.connect(str(tmp_copy))
    before_counts = {}
    for t in ("orgs", "users", "suppliers", "purchase_orders", "invoices", "audit_log"):
        before_counts[t] = before_conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    before_conn.close()

    # Run safe migrations directly against temp copy via sqlite connection logic
    import app.database as dbmod
    orig_engine = dbmod.engine
    from sqlalchemy import create_engine as ce
    dbmod.engine = ce(f"sqlite:///{tmp_copy}")
    try:
        dbmod.init_db()
    finally:
        dbmod.engine = orig_engine

    after_conn = sqlite3.connect(str(tmp_copy))
    for t, cnt in before_counts.items():
        after_cnt = after_conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        assert after_cnt >= cnt, f"{t} lost rows during migration: {cnt} -> {after_cnt}"
    # New columns present
    cols = [r[1] for r in after_conn.execute("PRAGMA table_info(suppliers)").fetchall()]
    assert "sst_number" in cols
    after_conn.close()
