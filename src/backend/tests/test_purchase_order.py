"""Tests for Purchase Order management (Phase 2)."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.purchase_order import (
    PO_STATUS_CLOSED, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_FULFILLED, PO_STATUS_ISSUED, PO_STATUS_PARTIAL,
    PurchaseOrder, PurchaseOrderLine,
)
from app.models.supplier import Supplier
from app.models.org import Organization
from app.services.purchase_order import (
    cancel_purchase_order, close_purchase_order, create_purchase_order,
    get_purchase_order, issue_purchase_order, list_purchase_orders,
    update_purchase_order, update_po_cumulative_quantities,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def sample_org_and_supplier(db_session):
    org = Organization(slug="test-org", name="Test Org", currency="MYR")
    db_session.add(org)
    db_session.flush()
    db_session.refresh(org)

    supplier = Supplier(
        org_id=org.id,
        display_name="Test Supplier Sdn Bhd",
        tax_id="CPT123456",
        is_active=True,
    )
    db_session.add(supplier)
    db_session.commit()
    db_session.refresh(org)
    db_session.refresh(supplier)
    return org, supplier


def test_create_purchase_order(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0001",
        ordered_at=today,
        currency="MYR",
        total_amount=10000.00,
        delivery_date=today + timedelta(days=7),
        payment_terms="Net 30",
        actor_id=uuid4(),
        lines=[
            {
                "description": "Automotive brake pads",
                "sku": "BP-001",
                "supplier_item_code": "SUPP-BP-001",
                "qty_ordered": 1000,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 10000.00,
            }
        ],
    )

    assert po.id is not None
    assert po.po_number == "PO-2026-0001"
    assert po.status == PO_STATUS_DRAFT
    assert po.supplier_id == supplier.id
    assert len(po.lines) == 1
    assert po.lines[0].supplier_item_code == "SUPP-BP-001"
    assert Decimal(str(po.lines[0].qty_ordered)) == Decimal("1000")


def test_po_issue_transition(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0002",
        ordered_at=today,
        total_amount=5000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Steel bolts",
                "sku": "SB-001",
                "qty_ordered": 500,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 5000.00,
            }
        ],
    )

    assert po.status == PO_STATUS_DRAFT

    issued_po = issue_purchase_order(db=db_session, po=po, actor_id=uuid4())
    assert issued_po.status == PO_STATUS_ISSUED


def test_po_cannot_issue_twice(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0003",
        ordered_at=today,
        total_amount=100.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Test item",
                "sku": "T-001",
                "qty_ordered": 10,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 100.00,
            }
        ],
    )

    issue_purchase_order(db=db_session, po=po, actor_id=uuid4())

    with pytest.raises(ValueError, match="Cannot issue PO"):
        issue_purchase_order(db=db_session, po=po, actor_id=uuid4())


def test_po_cancel(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0004",
        ordered_at=today,
        total_amount=2000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Test item",
                "sku": "T-002",
                "qty_ordered": 200,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 2000.00,
            }
        ],
    )

    cancelled_po = cancel_purchase_order(
        db=db_session, po=po, actor_id=uuid4(), reason="Supplier out of business"
    )
    assert cancelled_po.status == PO_STATUS_CANCELLED


def test_po_cannot_cancel_if_fulfilled(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0005",
        ordered_at=today,
        total_amount=100.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Test item",
                "sku": "T-003",
                "qty_ordered": 10,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 100.00,
            }
        ],
    )

    # Manually set to fulfilled to test the guard
    po.status = PO_STATUS_FULFILLED
    db_session.commit()

    with pytest.raises(ValueError, match="Cannot cancel PO"):
        cancel_purchase_order(db=db_session, po=po, actor_id=uuid4())


def test_po_outstanding_amount(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0006",
        ordered_at=today,
        total_amount=10000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Item A",
                "sku": "A-001",
                "qty_ordered": 1000,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 10000.00,
            }
        ],
    )

    # Initially nothing invoiced, outstanding = total
    outstanding = po.outstanding_amount
    assert outstanding == Decimal("10000.00")


def test_po_line_outstanding_qty(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0007",
        ordered_at=today,
        total_amount=5000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Item A",
                "sku": "A-001",
                "qty_ordered": 1000,
                "uom": "pieces",
                "unit_price": 5.00,
                "amount": 5000.00,
            }
        ],
    )

    line = po.lines[0]
    assert line.outstanding_qty == Decimal("1000")

    # Simulate partial receipt
    line.qty_received_cumulative = 600
    db_session.commit()
    db_session.refresh(line)
    assert line.outstanding_qty == Decimal("400")


def test_multi_line_po(db_session, sample_org_and_supplier):
    org, supplier = sample_org_and_supplier
    today = date.today()

    po = create_purchase_order(
        db=db_session,
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0008",
        ordered_at=today,
        total_amount=15000.00,
        actor_id=uuid4(),
        lines=[
            {
                "description": "Steel bolts",
                "sku": "SB-001",
                "supplier_item_code": "SUP-SB-001",
                "qty_ordered": 500,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 5000.00,
            },
            {
                "description": "Aluminium brackets",
                "sku": "AB-001",
                "supplier_item_code": "SUP-AB-001",
                "qty_ordered": 1000,
                "uom": "pieces",
                "unit_price": 10.00,
                "amount": 10000.00,
            },
        ],
    )

    assert len(po.lines) == 2
    assert po.lines[0].supplier_item_code == "SUP-SB-001"
    assert po.lines[1].supplier_item_code == "SUP-AB-001"


def test_po_org_isolation(db_session):
    org_a = Organization(slug="org-a", name="Org A", currency="MYR")
    org_b = Organization(slug="org-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.flush()
    db_session.refresh(org_a)
    db_session.refresh(org_b)
    supplier_a = Supplier(org_id=org_a.id, display_name="Supplier A", is_active=True)
    supplier_b = Supplier(org_id=org_b.id, display_name="Supplier B", is_active=True)
    db_session.add_all([supplier_a, supplier_b])
    db_session.commit()

    po_a = create_purchase_order(
        db=db_session,
        org_id=org_a.id,
        supplier_id=supplier_a.id,
        po_number="PO-A-001",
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

    # Org B cannot see Org A's PO
    po_from_b = get_purchase_order(db=db_session, po_id=po_a.id, org_id=org_b.id)
    assert po_from_b is None

    # Org A can see its own PO
    po_from_a = get_purchase_order(db=db_session, po_id=po_a.id, org_id=org_a.id)
    assert po_from_a is not None
    assert po_from_a.id == po_a.id
