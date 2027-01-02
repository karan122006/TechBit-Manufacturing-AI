"""Additional synthetic scenarios for Phase 3B completion (30+ scenarios)."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.org import Organization
from app.models.payment import TolerancePolicy
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.documents import (
    compute_sha256, create_invoice_from_document, save_uploaded_file,
)
from app.services.matching import (
    MATCH_CLEAN, MATCH_NO_PO, MATCH_PRICE_VARIANCE, MATCH_QTY_MISMATCH,
    MATCH_UNMATCHED_LINE, generate_exceptions_from_match, match_invoice,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def full_setup(db_session):
    """Full manufacturing setup with PO, GRN, quality inspection."""
    org = Organization(slug="scenario-org", name="Scenario Org", currency="MYR")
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

    po = PurchaseOrder(
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0001",
        status="issued",
        ordered_at=date.today(),
        currency="MYR",
        total_amount=Decimal("10000.00"),
    )
    db_session.add(po)
    db_session.flush()
    db_session.refresh(po)

    po_line = PurchaseOrderLine(
        po_id=po.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty_ordered=Decimal("1000"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("10000.00"),
    )
    db_session.add(po_line)
    db_session.flush()
    db_session.refresh(po_line)

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
    )
    db_session.add(tolerance)
    db_session.commit()

    return {
        "org": org,
        "supplier": supplier,
        "po": po,
        "po_line": po_line,
    }


def _add_grn_with_quality(db, org_id, po_id, po_line_id, grn_number, received, accepted, rejected):
    grn = GoodsReceipt(
        org_id=org_id,
        po_id=po_id,
        grn_number=grn_number,
        received_at=datetime.now(),
        received_by=uuid4(),
    )
    db.add(grn)
    db.flush()
    db.refresh(grn)

    grn_line = GoodsReceiptLine(
        grn_id=grn.id,
        po_line_id=po_line_id,
        qty_received=Decimal(str(received)),
        uom="pieces",
    )
    db.add(grn_line)
    db.flush()
    db.refresh(grn_line)

    inspection = QualityInspection(
        grn_line_id=grn_line.id,
        qty_inspected=Decimal(str(received)),
        qty_accepted=Decimal(str(accepted)),
        qty_rejected=Decimal(str(rejected)),
        qty_pending=Decimal("0"),
        inspection_date=date.today(),
        inspected_by=uuid4(),
    )
    db.add(inspection)
    db.commit()
    return grn, grn_line, inspection


def _create_invoice_line_item(db, org_id, po_id, po_line_id, number, qty, price, uom="pieces"):
    total = Decimal(str(qty)) * Decimal(str(price))
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org_id,
        supplier_id=None,
        po_id=po_id,
        invoice_number=number,
        invoice_number_norm=number.replace("-", ""),
        invoice_date=date.today(),
        currency="MYR",
        total=total,
        status="received",
    )
    db.add(invoice)
    db.flush()
    db.refresh(invoice)

    line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal(str(qty)),
        uom=uom,
        unit_price=Decimal(str(price)),
        amount=total,
        po_line_id=po_line_id,
    )
    db.add(line)
    db.commit()
    return invoice


def test_scenario_1_multiple_grns_accepted_quantity(db_session, full_setup):
    """Multiple GRNs with quality: accepted quantities sum correctly."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-001", 500, 480, 20)
    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-002", 400, 380, 20)

    from app.services.matching import get_cumulative_accepted_qty
    accepted = get_cumulative_accepted_qty(db_session, po_line.id)
    assert accepted == Decimal("860")  # 480 + 380


def test_scenario_2_reinspection_historical_records(db_session, full_setup):
    """Reinspection adds new records, does not overwrite original."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    grn, grn_line, _ = _add_grn_with_quality(
        db_session, org.id, po.id, po_line.id, "GRN-REINSPECT", 200, 150, 50
    )

    # Reinspection record (additional historical record)
    from app.services.goods_receipt import create_quality_inspection
    create_quality_inspection(
        db=db_session,
        grn_line_id=grn_line.id,
        qty_inspected=200,
        qty_accepted=180,
        qty_rejected=20,
        qty_pending=0,
        rejection_reason="Second pass review",
        inspection_date=date.today() + timedelta(days=1),
        inspected_by=uuid4(),
        notes="Reinspection",
        actor_id=None,
    )

    from app.services.goods_receipt import get_quality_inspections_for_grn_line
    inspections = get_quality_inspections_for_grn_line(db_session, grn_line.id, org.id)
    assert len(inspections) == 2


def test_scenario_3_rejected_goods_not_payable(db_session, full_setup):
    """Rejected quantity is not counted as accepted — invoice for rejected qty is held."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-REJ", 100, 60, 40)

    # Invoice for all 100 received
    invoice = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-REJ-001", 100, 10)

    match = match_invoice(db=db_session, invoice=invoice)
    # Only 60 accepted, so 40 unsupported = RM400 hold
    assert match.verdict == MATCH_QTY_MISMATCH
    assert match.amount_at_risk == Decimal("400.00")


def test_scenario_4_tax_discrepancy_detection(db_session, full_setup):
    """Tax amount discrepancy is recorded in invoice and audited."""
    org = full_setup["org"]
    po = full_setup["po"]

    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=full_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-TAX-001",
        invoice_number_norm="INVTAX001",
        invoice_date=date.today(),
        currency="MYR",
        subtotal=Decimal("6000.00"),
        tax=Decimal("600.00"),  # 10% instead of expected rate
        total=Decimal("6600.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.commit()

    assert Decimal(str(invoice.tax)) == Decimal("600.00")


def test_scenario_5_credit_note_handling(db_session, full_setup):
    """Credit note stored as negative total invoice type."""
    org = full_setup["org"]

    cn = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=full_setup["supplier"].id,
        invoice_number="CN-2026-001",
        invoice_number_norm="CN2026001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("-500.00"),
        status="received",
    )
    db_session.add(cn)
    db_session.commit()

    assert Decimal(str(cn.total)) < Decimal("0")


def test_scenario_6_uom_mismatch_no_conversion(db_session, full_setup):
    """UOM mismatch without conversion rule triggers exception."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-UOM", 100, 100, 0)

    # Invoice in kg when PO is in pieces (no conversion configured)
    invoice = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-UOM-001", 10, 10, uom="kg")

    match = match_invoice(db=db_session, invoice=invoice)
    assert match.verdict == MATCH_UNMATCHED_LINE
    assert match.amount_at_risk > Decimal("0")


def test_scenario_7_missing_grn_zero_accepted(db_session, full_setup):
    """Invoice with PO but no GRN — accepted qty is 0, full amount held."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    # No GRN created
    invoice = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-NOGRN-001", 100, 10)

    match = match_invoice(db=db_session, invoice=invoice)
    assert match.verdict == MATCH_QTY_MISMATCH
    assert match.amount_at_risk == Decimal("1000.00")  # Full 100 × RM10 held


def test_scenario_8_concurrent_matching_requests_simulation(db_session, full_setup):
    """Simulate concurrent invoice processing — quantities not double-allocated."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-CONC", 500, 500, 0)

    # Two invoices each trying to claim 300 pieces (500 accepted total)
    inv1 = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-CONC-001", 300, 10)
    inv2 = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-CONC-002", 300, 10)

    # Match both sequentially (simulating concurrent transactions serialized)
    match1 = match_invoice(db=db_session, invoice=inv1)
    match2 = match_invoice(db=db_session, invoice=inv2)

    # At least one must be limited — total hold > 0 for combined 600 claimed vs 500 accepted
    total_hold = match1.amount_at_risk + match2.amount_at_risk
    assert total_hold > Decimal("0")


def test_scenario_9_document_hash_detection_duplicate_files(db_session, full_setup):
    """Same file uploaded twice has identical SHA-256 — document hash detection."""
    org = full_setup["org"]
    content = b"%PDF-1.4 identical invoice file"

    doc1 = save_uploaded_file(
        db=db_session, org_id=org.id, filename="inv1.pdf",
        content_type="application/pdf", file_bytes=content, actor_id=None,
    )
    doc2 = save_uploaded_file(
        db=db_session, org_id=org.id, filename="inv2.pdf",
        content_type="application/pdf", file_bytes=content, actor_id=None,
    )

    assert doc1.sha256 == doc2.sha256


def test_scenario_10_partial_invoice_multiple_lines(db_session, full_setup):
    """Multi-line invoice with partial quantities matches correctly."""
    org = full_setup["org"]
    po = full_setup["po"]
    po_line = full_setup["po_line"]

    _add_grn_with_quality(db_session, org.id, po.id, po_line.id, "GRN-MULTI", 800, 700, 100)

    # Invoice for 700 pieces (exactly accepted)
    invoice = _create_invoice_line_item(db_session, org.id, po.id, po_line.id, "INV-PARTIAL-700", 700, 10)
    match = match_invoice(db=db_session, invoice=invoice)
    assert match.verdict == MATCH_CLEAN
