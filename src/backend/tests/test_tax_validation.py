"""Tests for deterministic invoice arithmetic and tax validation."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.tax_validation import run_tax_validation, validate_invoice_tax_and_math
from app.services.matching import match_invoice


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine)
    db = S()
    yield db
    db.close()


def _setup_invoice(db, total, subtotal=None, tax=0, line_qty=100, line_price=10):
    org = Organization(slug=f"tax-{uuid4().hex[:6]}", name="Tax Test")
    db.add(org)
    db.flush()
    doc = Document(
        org_id=org.id, channel="upload", storage_path="/t.pdf", sha256=uuid4().hex,
        mime="application/pdf", received_at=datetime.utcnow(),
    )
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=org.id, document_id=doc.id, invoice_number=f"T-{uuid4().hex[:6]}",
        invoice_number_norm="X", invoice_date=date.today(), currency="MYR",
        subtotal=Decimal(str(subtotal)) if subtotal is not None else None,
        tax=Decimal(str(tax)), freight=Decimal("0"),
        total=Decimal(str(total)), status="received",
    )
    db.add(inv)
    db.flush()
    line = InvoiceLine(
        invoice_id=inv.id, line_no=1, description="Test item",
        qty=Decimal(str(line_qty)), uom="pieces",
        unit_price=Decimal(str(line_price)), amount=Decimal(str(total)),
    )
    db.add(line)
    db.commit()
    return org, inv, line


def test_valid_arithmetic_passes(db_session):
    _, inv, lines = _setup_invoice(db_session, 600, subtotal=600, tax=0, line_qty=60, line_price=10)
    # Fix line amount to 600
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("600")
    line.qty = Decimal("60")
    db_session.commit()

    result = run_tax_validation(db_session, inv)
    assert result["valid"] is True
    assert len(result["issues"]) == 0


def test_line_amount_mismatch_detected(db_session):
    _, inv, _ = _setup_invoice(db_session, 1000, subtotal=1000, tax=0, line_qty=100, line_price=10)
    # Line says qty=100, price=10 but amount=1000 vs expected 1000? Change amount
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("999.00")
    db_session.commit()

    result = run_tax_validation(db_session, inv, create_exceptions=False)
    assert result["valid"] is False
    types = [i["type"] for i in result["issues"]]
    assert "line_arithmetic_mismatch" in types


def test_total_not_equal_subtotal_plus_tax_detected(db_session):
    _, inv, _ = _setup_invoice(db_session, 1200, subtotal=1000, tax=60, line_qty=100, line_price=10)
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("1000")
    db_session.commit()

    result = run_tax_validation(db_session, inv, create_exceptions=False)
    assert result["valid"] is False
    types = [i["type"] for i in result["issues"]]
    assert "total_mismatch" in types  # 1000 + 60 = 1060 != 1200


def test_incorrect_tax_rate_detected(db_session):
    _, inv, _ = _setup_invoice(db_session, 1150, subtotal=1000, tax=150, line_qty=100, line_price=10)
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("1000")
    db_session.commit()

    result = run_tax_validation(db_session, inv, create_exceptions=False)
    assert result["valid"] is False
    types = [i["type"] for i in result["issues"]]
    assert "incorrect_tax" in types  # 15% tax not in allowed rates


def test_tax_discrepancy_creates_exception_and_blocks_approval(db_session):
    _, inv, _ = _setup_invoice(db_session, 1150, subtotal=1000, tax=150, line_qty=100, line_price=10)
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("1000")
    db_session.commit()

    # Run through matching engine — tax validation runs too
    match = match_invoice(db_session, inv)
    assert match.verdict != "clean"
    assert inv.status == "exception"
    assert inv.gate_passed is False

    exs = db_session.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv.id).all()
    assert len(exs) >= 1


def test_credit_note_negative_tax_allowed(db_session):
    _, inv, _ = _setup_invoice(db_session, -500, subtotal=-500, tax=0, line_qty=-50, line_price=10)
    line = db_session.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).first()
    line.amount = Decimal("-500")
    db_session.commit()

    result = run_tax_validation(db_session, inv, create_exceptions=False)
    assert result["valid"] is True
