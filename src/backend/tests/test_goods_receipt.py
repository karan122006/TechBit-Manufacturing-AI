"""Tests for Goods Receipts and Quality Inspections (Phase 2)."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.goods_receipt import (
    create_goods_receipt, create_quality_inspection,
    get_goods_receipt, get_quality_inspections_for_grn_line,
    list_goods_receipts, update_po_cumulative_from_grn,
)
from app.services.purchase_order import create_purchase_order, issue_purchase_order


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def sample_po_with_lines(db_session):
    """Create org, supplier, issued PO with line items."""
    org = Organization(slug="grn-test-org", name="GRN Test Org", currency="MYR")
    db_session.add(org)
    db_session.flush()
    db_session.refresh(org)

    supplier = Supplier(
        org_id=org.id,
        display_name="Test Supplier",
        tax_id="CPT999888",
        is_active=True,
    )
    db_session.add(supplier)
    db_session.commit()
    db_session.refresh(org)
    db_session.refresh(supplier)

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-GRN-001",
        ordered_at=date.today(),
        total_amount=10000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Brake pads",
                "sku": "BP-001",
                "supplier_item_code": "SUP-BP-001",
                "qty_ordered": 1000,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 10000.00,
            }
        ],
    )
    issue_purchase_order(db=db_session, po=po, actor_id=uuid4())
    db_session.refresh(po)

    return org, supplier, po


def test_create_grn_against_po(db_session, sample_po_with_lines):
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-001",
        received_at=datetime.now(),
        received_by=uuid4(),
        delivery_reference="DEL-001",
        warehouse_reference="WH-A",
        source="manual",
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 700,
                "uom": "pieces",
            }
        ],
    )

    assert grn.id is not None
    assert grn.grn_number == "GRN-2026-001"
    assert grn.po_id == po.id
    assert len(grn.lines) == 1
    assert Decimal(str(grn.lines[0].qty_received)) == Decimal("700")


def test_multiple_grns_against_one_po(db_session, sample_po_with_lines):
    org, supplier, po = sample_po_with_lines

    # First GRN: 700 pieces
    grn1 = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-001",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 700,
                "uom": "pieces",
            }
        ],
    )

    # Second GRN: 300 pieces (partial delivery)
    grn2 = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-002",
        received_at=datetime.now() + timedelta(days=3),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 300,
                "uom": "pieces",
            }
        ],
    )

    # Update cumulative
    update_po_cumulative_from_grn(db=db_session, po=po, actor_id=uuid4())
    db_session.refresh(po)

    # Cumulative received should be 1000
    line = po.lines[0]
    assert Decimal(str(line.qty_received_cumulative)) == Decimal("1000")


def test_partial_quality_inspection(db_session, sample_po_with_lines):
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-003",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 700,
                "uom": "pieces",
            }
        ],
    )

    grn_line = grn.lines[0]

    # Quality inspection: 600 accepted, 100 rejected, 0 pending
    inspection = create_quality_inspection(
        db=db_session,
        grn_line_id=grn_line.id,
        qty_inspected=700,
        qty_accepted=600,
        qty_rejected=100,
        qty_pending=0,
        rejection_reason="Surface defect",
        inspection_date=date.today(),
        inspected_by=uuid4(),
        notes="100 pcs rejected due to surface scratches",
        actor_id=uuid4(),
    )

    assert inspection.qty_inspected == 700
    assert inspection.qty_accepted == 600
    assert inspection.qty_rejected == 100
    assert inspection.qty_pending == 0
    assert inspection.rejection_reason == "Surface defect"
    assert inspection.quantity_balance_valid is True


def test_quality_quantity_balance_enforcement(db_session, sample_po_with_lines):
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-004",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 100,
                "uom": "pieces",
            }
        ],
    )

    grn_line = grn.lines[0]

    # Invalid: 100 inspected != 50 + 30 + 10 = 90
    with pytest.raises(ValueError, match="Quantity balance failed"):
        create_quality_inspection(
            db=db_session,
            grn_line_id=grn_line.id,
            qty_inspected=100,
            qty_accepted=50,
            qty_rejected=30,
            qty_pending=10,
            actor_id=uuid4(),
        )


def test_quality_inspection_historical_records(db_session, sample_po_with_lines):
    """Quality inspections are historical — cannot silently overwrite."""
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-005",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 500,
                "uom": "pieces",
            }
        ],
    )

    grn_line = grn.lines[0]

    # First inspection: 400 accepted, 100 rejected, 0 pending
    insp1 = create_quality_inspection(
        db=db_session,
        grn_line_id=grn_line.id,
        qty_inspected=500,
        qty_accepted=400,
        qty_rejected=100,
        qty_pending=0,
        rejection_reason="Initial defect",
        inspection_date=date.today(),
        inspected_by=uuid4(),
        notes="First inspection",
        actor_id=uuid4(),
    )

    # Second inspection (reinspection): 300 accepted, 200 rejected, 0 pending
    insp2 = create_quality_inspection(
        db=db_session,
        grn_line_id=grn_line.id,
        qty_inspected=500,
        qty_accepted=300,
        qty_rejected=200,
        qty_pending=0,
        rejection_reason="Reinspection defect",
        inspection_date=date.today() + timedelta(days=2),
        inspected_by=uuid4(),
        notes="Reinspection after supplier rework",
        actor_id=uuid4(),
    )

    # Both inspections should exist (historical)
    inspections = get_quality_inspections_for_grn_line(
        db=db_session, grn_line_id=grn_line.id, org_id=org.id
    )
    assert len(inspections) == 2


def test_over_receipt_allowed_but_tracked(db_session, sample_po_with_lines):
    """Over-receipt is allowed at GRN level but should be flagged at matching."""
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-006",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 1200,  # More than the 1000 ordered
                "uom": "pieces",
            }
        ],
    )

    assert grn.lines[0].qty_received == 1200


def test_grn_against_cancelled_po_rejected(db_session, sample_po_with_lines):
    org, supplier, po = sample_po_with_lines

    from app.services.purchase_order import cancel_purchase_order
    cancel_purchase_order(db=db_session, po=po, actor_id=uuid4(), reason="Test")

    with pytest.raises(ValueError, match="cancelled"):
        create_goods_receipt(
            db=db_session,
            org_id=org.id,
            po_id=po.id,
            grn_number="GRN-2026-007",
            received_at=datetime.now(),
            actor_id=uuid4(),
            lines=[
                {
                    "po_line_id": po.lines[0].id,
                    "qty_received": 100,
                    "uom": "pieces",
                }
            ],
        )


def test_grn_org_isolation(db_session):
    """Org B cannot create GRN against Org A's PO."""
    org_a = Organization(slug="iso-a", name="Org A", currency="MYR")
    org_b = Organization(slug="iso-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.flush()
    db_session.refresh(org_a)
    db_session.refresh(org_b)
    supplier_a = Supplier(org_id=org_a.id, display_name="Supplier A", is_active=True)
    db_session.add(supplier_a)
    db_session.commit()

    po_a = create_purchase_order(
        db=db_session,
        org_id=org_a.id,
        supplier_id=supplier_a.id,
        po_number="PO-ISO-A-001",
        ordered_at=date.today(),
        total_amount=1000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Item A",
                "sku": "A-001",
                "qty_ordered": 100,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 1000.00,
            }
        ],
    )

    # Org B tries to create GRN against Org A's PO — should fail
    with pytest.raises(ValueError, match="not found"):
        create_goods_receipt(
            db=db_session,
            org_id=org_b.id,
            po_id=po_a.id,
            grn_number="GRN-ISO-B-001",
            received_at=datetime.now(),
            actor_id=uuid4(),
            lines=[
                {
                    "po_line_id": po_a.lines[0].id,
                    "qty_received": 50,
                    "uom": "pieces",
                }
            ],
        )


def test_received_equals_accepted_plus_rejected_plus_pending(db_session, sample_po_with_lines):
    """Enforce: qty_inspected = qty_accepted + qty_rejected + qty_pending."""
    org, supplier, po = sample_po_with_lines

    grn = create_goods_receipt(
        db=db_session,
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-008",
        received_at=datetime.now(),
        actor_id=uuid4(),
        lines=[
            {
                "po_line_id": po.lines[0].id,
                "qty_received": 200,
                "uom": "pieces",
            }
        ],
    )

    grn_line = grn.lines[0]

    # Valid: 200 = 150 + 30 + 20
    inspection = create_quality_inspection(
        db=db_session,
        grn_line_id=grn_line.id,
        qty_inspected=200,
        qty_accepted=150,
        qty_rejected=30,
        qty_pending=20,
        rejection_reason="Minor defect",
        inspection_date=date.today(),
        inspected_by=uuid4(),
        notes="Pending reinspection",
        actor_id=uuid4(),
    )

    assert inspection.quantity_balance_valid is True
    assert Decimal(str(inspection.qty_inspected)) == Decimal("200")
    assert Decimal(str(inspection.qty_accepted)) == Decimal("150")
    assert Decimal(str(inspection.qty_rejected)) == Decimal("30")
    assert Decimal(str(inspection.qty_pending)) == Decimal("20")
