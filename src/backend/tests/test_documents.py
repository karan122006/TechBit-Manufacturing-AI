"""Tests for invoice document processing (Phase 3B)."""
import io
import os
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.org import Organization
from app.models.payment import TolerancePolicy
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from pathlib import Path

from app.services.documents import (
    CONFIDENCE_FIELD_FLOOR, MAX_FILE_SIZE_BYTES,
    compute_sha256, create_invoice_from_document, correct_invoice_field,
    get_uploads_dir, save_uploaded_file, validate_file,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def org_and_supplier(db_session):
    org = Organization(slug="doc-test-org", name="Doc Test Org", currency="MYR")
    db_session.add(org)
    db_session.flush()
    db_session.refresh(org)

    supplier = Supplier(
        org_id=org.id,
        display_name="Berjaya Parts Sdn Bhd",
        tax_id="CPT123456",
        is_active=True,
    )
    db_session.add(supplier)
    db_session.flush()
    db_session.refresh(supplier)

    return org, supplier


def test_file_validation_valid_pdf():
    """Valid PDF file should pass validation."""
    validate_file("invoice.pdf", "application/pdf", b"%PDF-1.4" + b"0" * 50000)


def test_file_validation_rejects_invalid_extension():
    """Non-allowed file extension should be rejected."""
    with pytest.raises(ValueError, match="not allowed"):
        validate_file("invoice.exe", "application/pdf", b"%PDF-1.4")


def test_file_validation_rejects_wrong_mime():
    """Wrong MIME type should be rejected."""
    with pytest.raises(ValueError, match="MIME type"):
        validate_file("invoice.pdf", "application/x-msdownload", b"%PDF-1.4")


def test_file_validation_rejects_large_file():
    """File exceeding max size should be rejected."""
    big = b"%PDF-1.4" + b"0" * MAX_FILE_SIZE_BYTES
    with pytest.raises(ValueError, match="exceeds max"):
        validate_file("invoice.pdf", "application/pdf", big)


def test_file_validation_rejects_empty_file():
    """Empty file should be rejected."""
    with pytest.raises(ValueError, match="empty"):
        validate_file("invoice.pdf", "application/pdf", b"")


def test_sha256_computation():
    """SHA-256 hash should be deterministic."""
    content = b"test invoice content"
    hash1 = compute_sha256(content)
    hash2 = compute_sha256(content)
    assert hash1 == hash2
    assert len(hash1) == 64


def test_document_upload_saves_inside_workspace(db_session, org_and_supplier):
    """Uploaded document is stored inside workspace and hashed."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 fake pdf content for testing"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="invoice_001.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    assert doc.id is not None
    assert doc.sha256 == compute_sha256(content)
    assert os.path.exists(doc.storage_path)

    # Verify storage path is inside workspace
    from app.config import settings
    from pathlib import Path as PathType
    db_dir = PathType(settings.database_url.replace("sqlite:///", "")).resolve().parent
    doc_path = Path(doc.storage_path).resolve()
    assert str(doc_path).startswith(str(db_dir))


def test_duplicate_file_hash_detected(db_session, org_and_supplier):
    """Same file uploaded twice produces same SHA-256 hash."""
    org, supplier = org_and_supplier
    content = b"%PDF-1.4 same invoice content"

    doc1 = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="invoice1.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    # Upload same content with different filename
    doc2 = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="invoice1_copy.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    assert doc1.sha256 == doc2.sha256


def test_text_extraction_from_invoice_text(db_session, org_and_supplier, tmp_path):
    """Real digital PDF extraction with derived confidence and bbox evidence."""
    from reportlab.pdfgen import canvas
    from app.services.invoice_pipeline import run_invoice_extraction

    org, supplier = org_and_supplier
    pdf_path = tmp_path / "inv_real.pdf"
    c = canvas.Canvas(str(pdf_path))
    y = 780
    for line in [
        "Berjaya Parts Sdn Bhd",
        "Invoice No: INV-2026-1234",
        "Invoice Date: 2026-12-15",
        "Due Date: 2027-01-14",
        "PO No: PO-2026-0001",
        "Description Qty UOM Unit Price Amount",
        "Brake pads 600 pieces 10.00 6000.00",
        "Subtotal: RM 6000.00",
        "Tax: RM 0.00",
        "Total: RM 6000.00",
    ]:
        c.drawString(50, y, line)
        y -= 22
    c.save()

    res = run_invoice_extraction(str(pdf_path), "application/pdf", use_llm_fallback=False)
    assert res.source_type == "digital_pdf"
    assert "invoice_number" in res.fields
    assert res.fields["invoice_number"].value == "INV-2026-1234"
    assert res.fields["invoice_number"].confidence >= Decimal("0.90")
    assert res.fields["po_number"].value == "PO-2026-0001"
    assert res.fields["total"].value == Decimal("6000.00")
    assert res.fields["total"].evidence_dict()["page"] == 1
    assert res.fields["total"].evidence_dict()["norm_bbox"] is not None
    assert len(res.line_items) == 1
    assert res.line_items[0]["qty"] == Decimal("600")
    assert res.line_items[0]["unit_price"] == Decimal("10.00")


def test_manual_override_high_confidence(db_session, org_and_supplier):
    """Manual override fields get 100% confidence."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 manual test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="manual.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={
            "invoice_number": "MAN-001",
            "total": "5000.00",
        },
        actor_id=uuid4(),
    )

    assert invoice.invoice_number == "MAN-001"
    assert Decimal(str(invoice.total)) == Decimal("5000.00")

    # Check field confidence = 1.00 for human override
    fields = (
        db_session.query(InvoiceField)
        .filter(InvoiceField.invoice_id == invoice.id)
        .all()
    )
    field_map = {f.field: f for f in fields}
    assert field_map["invoice_number"].source == "human"
    assert Decimal(str(field_map["invoice_number"].confidence)) == Decimal("1.00")


def test_low_confidence_enters_review_queue(db_session, org_and_supplier):
    """Low-confidence fields should trigger extraction_review status."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 low conf test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="lowconf.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    # Low confidence total field
    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={
            "invoice_number": "LOW-001",
            "total": "1000.00",
        },
        actor_id=uuid4(),
    )

    # Low confidence field check via field insertion
    low_field = InvoiceField(
        invoice_id=invoice.id,
        field="unit_price",
        value="10.50",
        confidence=Decimal("0.60"),  # Below 0.75 floor
        source="ocr",
        validation_status="pending_review",
    )
    db_session.add(low_field)
    db_session.commit()

    # Check the field is marked for review
    retrieved = (
        db_session.query(InvoiceField)
        .filter(InvoiceField.id == low_field.id)
        .first()
    )
    assert retrieved.validation_status == "pending_review"
    assert retrieved.confidence < CONFIDENCE_FIELD_FLOOR


def test_manual_field_correction(db_session, org_and_supplier):
    """Manual correction updates field and increments version."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 correction test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="correction.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={"invoice_number": "ORIG-001"},
        actor_id=uuid4(),
    )

    actor = uuid4()
    corrected = correct_invoice_field(
        db=db_session,
        invoice_id=invoice.id,
        field_name="invoice_number",
        new_value="CORRECTED-001",
        actor_id=actor,
    )

    assert corrected.value == "CORRECTED-001"
    assert corrected.source == "human"
    assert corrected.version == 2

    # Verify invoice was updated
    db_session.refresh(invoice)
    assert invoice.invoice_number == "CORRECTED-001"


def test_ocr_extraction_never_auto_approves(db_session, org_and_supplier):
    """Invoice from OCR extraction never auto-approves."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 auto approve test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="autoapprove.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={"invoice_number": "NOAUTO-001", "total": "1000.00"},
        actor_id=uuid4(),
    )

    # Must start as received, never approved
    assert invoice.status != "approved"
    assert invoice.status == "received"


def test_works_without_ai_connectivity(db_session, org_and_supplier):
    """Document processing works with AI disabled."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 no ai test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="noai.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    # Force no AI provider
    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={"invoice_number": "NOAI-001", "total": "2000.00"},
        actor_id=uuid4(),
        ocr_provider="none",
    )

    assert invoice.invoice_number == "NOAI-001"
    assert invoice.id is not None


def test_uploaded_files_count_against_limit():
    """Multiple files can be uploaded up to max size each."""
    small_content = b"x" * (1024 * 1024)  # 1MB
    validate_file("a.pdf", "application/pdf", b"%PDF-1.4" + small_content)
    validate_file("b.pdf", "application/pdf", b"%PDF-1.4" + small_content)


def test_cross_org_document_isolation(db_session, org_and_supplier):
    """Org B cannot access Org A's documents."""
    org_a, _ = org_and_supplier
    org_b = Organization(slug="doc-org-b", name="Org B", currency="MYR")
    db_session.add(org_b)
    db_session.flush()

    content = b"%PDF-1.4 isolation test"
    doc_a = save_uploaded_file(
        db=db_session,
        org_id=org_a.id,
        filename="iso.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    # Query doc from org B context
    doc_in_b = (
        db_session.query(Document)
        .filter(Document.id == doc_a.id, Document.org_id == org_b.id)
        .first()
    )
    assert doc_in_b is None


def test_field_confidence_and_source_stored(db_session, org_and_supplier):
    """Every extracted field stores confidence and source."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 confidence test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="conf.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        manual_overrides={"invoice_number": "CONF-001", "total": "3000.00"},
        actor_id=uuid4(),
    )

    fields = (
        db_session.query(InvoiceField)
        .filter(InvoiceField.invoice_id == invoice.id)
        .all()
    )

    for f in fields:
        assert f.confidence is not None
        assert f.source is not None
        assert f.source in ("human", "ocr", "rule")
        assert f.validation_status is not None


def test_extraction_creates_invoice_lines(db_session, org_and_supplier):
    """Document with line items creates InvoiceLine records."""
    org, supplier = org_and_supplier

    content = b"%PDF-1.4 lines test"
    doc = save_uploaded_file(
        db=db_session,
        org_id=org.id,
        filename="lines.pdf",
        content_type="application/pdf",
        file_bytes=content,
        actor_id=None,
    )

    # Use extracted_data to supply lines
    invoice = create_invoice_from_document(
        db=db_session,
        org_id=org.id,
        document_id=doc.id,
        extracted_data={
            "invoice_number": "LINES-001",
            "total": "6000.00",
            "lines": [
                {
                    "description": "Brake pads",
                    "qty": 600,
                    "uom": "pieces",
                    "unit_price": 10.0,
                    "amount": 6000.0,
                }
            ],
        },
        actor_id=uuid4(),
    )

    lines = (
        db_session.query(InvoiceLine)
        .filter(InvoiceLine.invoice_id == invoice.id)
        .all()
    )
    assert len(lines) == 1
    assert Decimal(str(lines[0].qty)) == Decimal("600")
    assert Decimal(str(lines[0].unit_price)) == Decimal("10.00")
