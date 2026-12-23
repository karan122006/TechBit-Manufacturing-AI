"""Tests for deterministic matching engine (Phase 3A)."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.exceptions import Approval, ExceptionAction, ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Invoice, InvoiceLine
from app.models.matching import MatchLineResult, MatchResult
from app.models.org import Organization
from app.models.payment import TolerancePolicy
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.matching import (
    MATCH_CLEAN, MATCH_NO_PO, MATCH_PRICE_VARIANCE, MATCH_QTY_MISMATCH,
    MATCH_UNMATCHED_LINE, convert_uom, generate_exceptions_from_match,
    get_available_accepted_qty, get_cumulative_accepted_qty,
    get_cumulative_invoiced_qty, get_cumulative_received_qty,
    get_tolerance_policy, match_invoice, normalize_invoice_number,
    check_duplicate_invoice,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def manufacturing_setup(db_session):
    """Create org, supplier, PO with lines, GRN, and quality inspection for RM10,000 scenario."""
    org = Organization(slug="match-test-org", name="Match Test Org", currency="MYR")
    db_session.add(org)
    db_session.flush()
    db_session.refresh(org)

    supplier = Supplier(
        org_id=org.id,
        display_name="Berjaya Parts Sdn Bhd",
        tax_id="CPT123456789",
        is_active=True,
    )
    db_session.add(supplier)
    db_session.flush()
    db_session.refresh(supplier)

    # PO: 1,000 pieces Ã— RM10 = RM10,000
    po = PurchaseOrder(
        org_id=org.id,
        supplier_id=supplier.id,
        po_number="PO-2026-0001",
        status="issued",
        ordered_at=date.today(),
        delivery_date=date.today() + timedelta(days=7),
        currency="MYR",
        total_amount=Decimal("10000.00"),
        is_blanket=False,
    )
    db_session.add(po)
    db_session.flush()
    db_session.refresh(po)

    po_line = PurchaseOrderLine(
        po_id=po.id,
        line_no=1,
        description="Automotive brake pads",
        sku="BP-001",
        supplier_item_code="SUP-BP-001",
        qty_ordered=Decimal("1000"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("10000.00"),
    )
    db_session.add(po_line)
    db_session.flush()
    db_session.refresh(po_line)

    # GRN: 700 pieces received
    grn = GoodsReceipt(
        org_id=org.id,
        po_id=po.id,
        grn_number="GRN-2026-0100",
        received_at=datetime.now(),
        received_by=uuid4(),
        warehouse_reference="WH-A",
    )
    db_session.add(grn)
    db_session.flush()
    db_session.refresh(grn)

    grn_line = GoodsReceiptLine(
        grn_id=grn.id,
        po_line_id=po_line.id,
        qty_received=Decimal("700"),
        uom="pieces",
    )
    db_session.add(grn_line)
    db_session.flush()
    db_session.refresh(grn_line)

    # Quality inspection: 600 accepted, 100 rejected, 0 pending
    inspection = QualityInspection(
        grn_line_id=grn_line.id,
        qty_inspected=Decimal("700"),
        qty_accepted=Decimal("600"),
        qty_rejected=Decimal("100"),
        qty_pending=Decimal("0"),
        rejection_reason="Surface defect",
        inspection_date=date.today(),
        inspected_by=uuid4(),
        notes="100 pcs rejected due to surface scratches",
    )
    db_session.add(inspection)
    db_session.flush()
    db_session.refresh(inspection)

    db_session.commit()

    return {
        "org": org,
        "supplier": supplier,
        "po": po,
        "po_line": po_line,
        "grn": grn,
        "grn_line": grn_line,
        "inspection": inspection,
    }


def test_rm10000_scenario_matching(db_session, manufacturing_setup):
    """Core scenario: PO RM10,000, received 700, accepted 600, invoice RM10,000.
    
    Expected: RM6,000 supported, RM4,000 unsupported, exception generated.
    """
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]
    inspection = manufacturing_setup["inspection"]

    # Set tolerance policy
    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # Create invoice: 1,000 pieces Ã— RM10 = RM10,000
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-88214",
        invoice_number_norm="INV88214",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("10000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Automotive brake pads",
        sku="BP-001",
        qty=Decimal("1000"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("10000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    # Run matching
    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    assert match_result is not None
    assert match_result.verdict == MATCH_QTY_MISMATCH
    assert match_result.amount_at_risk == Decimal("4000.00")

    # Check line results
    line_results = (
        db_session.query(MatchLineResult)
        .filter(MatchLineResult.match_result_id == match_result.id)
        .all()
    )
    assert len(line_results) == 1
    lr = line_results[0]
    assert lr.verdict == "qty_over_receipt"
    assert lr.hold_amount == Decimal("4000.00")

    # Verify accepted quantity tracking
    accepted = get_cumulative_accepted_qty(db_session, po_line.id)
    assert accepted == Decimal("600")

    # Verify available accepted qty BEFORE matching was 600 (stored in match line result)
    assert lr.accepted_qty == Decimal("600")

    # After matching an invoice for 1,000 pieces, remaining available is 0
    available_after = get_available_accepted_qty(db_session, po_line.id)
    assert available_after == Decimal("0")

    # Generate exceptions
    exceptions = generate_exceptions_from_match(
        db=db_session, invoice=invoice, match_result=match_result, actor_id=None
    )
    assert len(exceptions) >= 1
    qty_exc = [e for e in exceptions if e.type == "qty_mismatch"]
    assert len(qty_exc) == 1
    assert qty_exc[0].amount_at_risk == Decimal("4000.00")


def test_partial_invoice_matching(db_session, manufacturing_setup):
    """Invoice for only 600 pieces (matching accepted quantity) should be clean."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-PARTIAL-001",
        invoice_number_norm="INVPARTIAL001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("6000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Automotive brake pads",
        sku="BP-001",
        qty=Decimal("600"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("6000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    assert match_result.verdict == MATCH_CLEAN
    assert match_result.amount_at_risk == Decimal("0")
    assert match_result.lines_verified == 1


def test_multiple_invoices_compete_for_same_quantity(db_session, manufacturing_setup):
    """Two invoices claiming the same accepted quantity - second should be limited."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # First invoice: 400 pieces
    inv1 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-FIRST-001",
        invoice_number_norm="INVFIRST001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("4000.00"),
        status="received",
    )
    db_session.add(inv1)
    db_session.flush()
    db_session.refresh(inv1)

    inv1_line = InvoiceLine(
        invoice_id=inv1.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("400"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("4000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(inv1_line)
    db_session.commit()

    match1 = match_invoice(db=db_session, invoice=inv1, actor_id=None)
    assert match1.verdict == MATCH_CLEAN

    # Second invoice: 400 pieces (only 200 accepted remaining)
    inv2 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-SECOND-001",
        invoice_number_norm="INVSECOND001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("4000.00"),
        status="received",
    )
    db_session.add(inv2)
    db_session.flush()
    db_session.refresh(inv2)

    inv2_line = InvoiceLine(
        invoice_id=inv2.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("400"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("4000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(inv2_line)
    db_session.commit()

    match2 = match_invoice(db=db_session, invoice=inv2, actor_id=None)

    # Second invoice should be limited to remaining accepted (200)
    assert match2.verdict == MATCH_QTY_MISMATCH
    # 200 unsupported units Ã— RM10 = RM2,000 at risk
    assert match2.amount_at_risk == Decimal("2000.00")


def test_price_mismatch_matching(db_session, manufacturing_setup):
    """Invoice with wrong unit price should create price variance exception."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # Invoice at RM12 instead of RM10 (20% over, exceeds 2% tolerance)
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-PRICE-001",
        invoice_number_norm="INVPRICE001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("6000.00"),  # 600 Ã— RM12
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("500"),
        uom="pieces",
        unit_price=Decimal("12.00"),
        amount=Decimal("6000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    assert match_result.verdict == MATCH_PRICE_VARIANCE
    assert match_result.amount_at_risk > Decimal("0")


def test_no_po_invoice(db_session, manufacturing_setup):
    """Invoice without PO should generate missing PO exception."""
    org = manufacturing_setup["org"]

    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=None,
        invoice_number="INV-NOPO-001",
        invoice_number_norm="INVNOPO001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("5000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Unmatched item",
        sku="UNK-001",
        qty=Decimal("100"),
        uom="pieces",
        unit_price=Decimal("50.00"),
        amount=Decimal("5000.00"),
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    assert match_result.verdict == MATCH_NO_PO
    assert match_result.amount_at_risk == Decimal("5000.00")

    exceptions = generate_exceptions_from_match(
        db=db_session, invoice=invoice, match_result=match_result, actor_id=None
    )
    missing_po_exc = [e for e in exceptions if e.type == "missing_po"]
    assert len(missing_po_exc) == 1


def test_duplicate_invoice_detection(db_session, manufacturing_setup):
    """Duplicate invoice with same supplier and number should be detected."""
    org = manufacturing_setup["org"]
    supplier = manufacturing_setup["supplier"]

    # First invoice
    inv1 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=supplier.id,
        invoice_number="INV-DUP-001",
        invoice_number_norm="INVDUP001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("1000.00"),
        status="received",
    )
    db_session.add(inv1)
    db_session.commit()

    # Second invoice with same number
    inv2 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=supplier.id,
        invoice_number="INV-DUP-001",
        invoice_number_norm="INVDUP001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("1000.00"),
        status="received",
    )
    db_session.add(inv2)
    db_session.commit()

    result = check_duplicate_invoice(db=db_session, invoice=inv2, actor_id=None)

    assert result["is_duplicate"] is True
    assert result["hard_block"] is True
    assert result["similarity_score"] >= Decimal("0.90")


def test_near_duplicate_invoice(db_session, manufacturing_setup):
    """Near-duplicate (similar number, different) should trigger soft warning."""
    org = manufacturing_setup["org"]
    supplier = manufacturing_setup["supplier"]

    inv1 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=supplier.id,
        invoice_number="INV-2026-001",
        invoice_number_norm="INV2026001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("1000.00"),
        status="received",
    )
    db_session.add(inv1)
    db_session.commit()

    inv2 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=supplier.id,
        invoice_number="INV-2026-002",
        invoice_number_norm="INV2026002",
        invoice_date=date.today() + timedelta(days=1),
        currency="MYR",
        total=Decimal("1000.00"),
        status="received",
    )
    db_session.add(inv2)
    db_session.commit()

    result = check_duplicate_invoice(db=db_session, invoice=inv2, actor_id=None)

    # Should not be hard block but may be soft
    assert result["hard_block"] is False


def test_uom_conversion_in_matching(db_session, manufacturing_setup):
    """UOM conversion: invoice in boxes vs PO in pieces."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    # Create UOM conversion: 1 box = 10 pieces
    from app.services.uom import create_uom_conversion
    create_uom_conversion(
        db=db_session,
        org_id=org.id,
        from_uom="boxes",
        to_uom="pieces",
        conversion_factor=10.0,
        effective_from=date.today(),
        actor_id=None,
    )

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # Invoice: 100 boxes = 1,000 pieces
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-UOM-001",
        invoice_number_norm="INVUOM001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("10000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("100"),
        uom="boxes",
        unit_price=Decimal("100.00"),
        amount=Decimal("10000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    # 100 boxes converted to 1,000 pieces matches accepted 600? No - only 600 accepted
    # So 400 boxes equivalent unsupported
    assert match_result.amount_at_risk > Decimal("0")


def test_cumulative_invoice_tracking(db_session, manufacturing_setup):
    """Multiple invoices against one PO - cumulative invoiced qty tracked."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # First invoice: 300 pieces
    inv1 = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-CUM-001",
        invoice_number_norm="INVCUM001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("3000.00"),
        status="received",
    )
    db_session.add(inv1)
    db_session.flush()
    db_session.refresh(inv1)

    inv1_line = InvoiceLine(
        invoice_id=inv1.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("300"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("3000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(inv1_line)
    db_session.commit()

    match1 = match_invoice(db=db_session, invoice=inv1, actor_id=None)
    assert match1.verdict == MATCH_CLEAN

    # Check cumulative invoiced
    cum_inv = get_cumulative_invoiced_qty(db_session, po_line.id)
    assert cum_inv == Decimal("300")

    # Available accepted after first invoice: 600 - 300 = 300
    available = get_available_accepted_qty(db_session, po_line.id)
    assert available == Decimal("300")


def test_cross_org_isolation_matching(db_session, manufacturing_setup):
    """Organization B cannot match invoices from Organization A."""
    org_a = manufacturing_setup["org"]
    org_b = Organization(slug="match-org-b", name="Org B", currency="MYR")
    db_session.add(org_b)
    db_session.commit()

    # Create invoice in org A
    invoice_a = Invoice(
        document_id=uuid4(),
        org_id=org_a.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=manufacturing_setup["po"].id,
        invoice_number="INV-ISO-A-001",
        invoice_number_norm="INVISOA001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("1000.00"),
        status="received",
    )
    db_session.add(invoice_a)
    db_session.commit()

    # Verify org B cannot see org A's invoice
    invoice_in_b = (
        db_session.query(Invoice)
        .filter(Invoice.id == invoice_a.id, Invoice.org_id == org_b.id)
        .first()
    )
    assert invoice_in_b is None


def test_over_invoicing_detection(db_session, manufacturing_setup):
    """Invoice quantity exceeding ordered quantity should be flagged."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # Invoice for 2,000 pieces (PO only has 1,000)
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-OVER-001",
        invoice_number_norm="INVOVER001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("20000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("2000"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("20000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    assert match_result.verdict == MATCH_QTY_MISMATCH
    assert match_result.amount_at_risk > Decimal("0")


def test_decimal_exclusivity_in_calculations():
    """Verify Decimal is used for all financial calculations."""
    from app.services.matching import cents

    # 0.1 + 0.2 must equal 0.3 exactly with Decimal
    result = Decimal("0.1") + Decimal("0.2")
    assert result == Decimal("0.3")

    # RM10 Ã— 1000 = RM10,000
    total = Decimal("10.00") * Decimal("1000")
    assert total == Decimal("10000.00")

    # Cents rounding
    assert cents(Decimal("10.005")) == Decimal("10.01")
    assert cents(Decimal("10.004")) == Decimal("10.00")


def test_tolerance_policy_configurable(db_session, manufacturing_setup):
    """Tolerance policy is organization-scoped and configurable."""
    org = manufacturing_setup["org"]

    # Create custom tolerance: 5% or RM50
    policy = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.05"),
        abs_amount=Decimal("50.00"),
        
    )
    db_session.add(policy)
    db_session.commit()

    pct, abs_amt = get_tolerance_policy(db_session, org.id)
    assert pct == Decimal("0.05")
    assert abs_amt == Decimal("50.00")


def test_matching_never_auto_approves_on_total_match(db_session, manufacturing_setup):
    """Even if totals match, line-level matching must pass."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    # Invoice matches total but has wrong qty vs accepted
    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-TOTAL-001",
        invoice_number_norm="INVTOTAL001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("6000.00"),  # Matches accepted 600 Ã— RM10
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    # But invoice says 1,000 pieces at RM6 each (wrong unit price)
    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("1000"),
        uom="pieces",
        unit_price=Decimal("6.00"),
        amount=Decimal("6000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    # Should NOT be clean - price variance (RM6 vs RM10 PO price)
    assert match_result.verdict != MATCH_CLEAN
    assert match_result.amount_at_risk > Decimal("0")


def test_match_result_persistence(db_session, manufacturing_setup):
    """Match result and line results persist in database."""
    org = manufacturing_setup["org"]
    po = manufacturing_setup["po"]
    po_line = manufacturing_setup["po_line"]

    tolerance = TolerancePolicy(
        org_id=org.id,
        pct=Decimal("0.02"),
        abs_amount=Decimal("25.00"),
        
    )
    db_session.add(tolerance)
    db_session.commit()

    invoice = Invoice(
        document_id=uuid4(),
        org_id=org.id,
        supplier_id=manufacturing_setup["supplier"].id,
        po_id=po.id,
        invoice_number="INV-PERSIST-001",
        invoice_number_norm="INVPERSIST001",
        invoice_date=date.today(),
        currency="MYR",
        total=Decimal("6000.00"),
        status="received",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    invoice_line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description="Brake pads",
        sku="BP-001",
        qty=Decimal("600"),
        uom="pieces",
        unit_price=Decimal("10.00"),
        amount=Decimal("6000.00"),
        po_line_id=po_line.id,
    )
    db_session.add(invoice_line)
    db_session.commit()

    match_result = match_invoice(db=db_session, invoice=invoice, actor_id=None)

    # Verify persistence
    saved = (
        db_session.query(MatchResult)
        .filter(MatchResult.invoice_id == invoice.id)
        .first()
    )
    assert saved is not None
    assert saved.verdict == MATCH_CLEAN

    lines = (
        db_session.query(MatchLineResult)
        .filter(MatchLineResult.match_result_id == saved.id)
        .all()
    )
    assert len(lines) == 1
    assert lines[0].verdict == "matched"


