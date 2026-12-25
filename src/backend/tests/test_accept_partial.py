"""accept_partial: no crash, never approves while other exceptions are open, and the hold is enforced on payment."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.supplier import Supplier
from app.services.exceptions import perform_exception_action
from app.services.payments import payable_amount, record_payment


@pytest.fixture
def setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    org = Organization(slug=f"ap-{uuid4().hex[:6]}", name="AP Sdn Bhd")
    db.add(org); db.flush()
    sup = Supplier(org_id=org.id, display_name="Sinar Elektronik Sdn Bhd", is_active=True)
    db.add(sup); db.flush()
    inv = Invoice(document_id=uuid4(), org_id=org.id, supplier_id=sup.id, invoice_number="INV-AP-1",
                  invoice_number_norm="INVAP1", invoice_date=date(2026, 12, 20), currency="MYR",
                  subtotal=Decimal("1000.00"), tax=Decimal("0"), total=Decimal("1000.00"), status="exception")
    db.add(inv); db.flush()
    yield db, org, inv
    db.close()


def _exc(db, org, inv, typ):
    e = ExceptionRecord(org_id=org.id, invoice_id=inv.id, type=typ, status="open", amount_at_risk=Decimal("400"),
                        reason=f"{typ} test", sla_due_at=datetime.utcnow() + timedelta(days=2))
    db.add(e); db.flush()
    return e


def test_accept_partial_keeps_invoice_blocked_while_other_exceptions_open(setup):
    db, org, inv = setup
    qty = _exc(db, org, inv, "qty_mismatch")
    _exc(db, org, inv, "incorrect_tax")
    perform_exception_action(db, qty, uuid4(), "admin", "accept_partial",
                             comment="Pay received qty", pay_amount=Decimal("600"), hold_amount=Decimal("400"))
    db.refresh(inv)
    assert inv.status == "exception"


def test_accept_partial_approves_and_payment_respects_the_hold(setup):
    db, org, inv = setup
    qty = _exc(db, org, inv, "qty_mismatch")
    perform_exception_action(db, qty, uuid4(), "admin", "accept_partial",
                             comment="Pay received qty", pay_amount=Decimal("600"), hold_amount=Decimal("400"))
    db.refresh(inv)
    assert inv.status == "approved"
    assert payable_amount(db, inv) == Decimal("600.00")
    with pytest.raises(ValueError, match="held back 400"):
        record_payment(db, inv.id, org.id, 1000)
    record_payment(db, inv.id, org.id, 600)
    db.refresh(inv)
    assert inv.status == "paid"
