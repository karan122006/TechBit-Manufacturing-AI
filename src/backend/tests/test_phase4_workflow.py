"""Tests for operational workflow: exceptions, approvals, payments (Phase 4)."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.audit import AuditLog
from app.models.exceptions import Approval, ExceptionAction, ExceptionRecord
from app.models.invoice import Document, Invoice
from app.models.org import Organization
from app.models.payment import PaymentRecord
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.services.exceptions import (
    ACTION_ACCEPT_PARTIAL, ACTION_APPROVE, ACTION_ESCALATE, ACTION_HOLD_PAYMENT,
    ACTION_REJECT, ACTION_REQUEST_CLARIFICATION, perform_exception_action,
)
from app.services.payments import get_invoice_payments_total, get_payment_calendar, record_payment
from app.services.audit import get_last_audit_hash


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def workflow_setup(db_session):
    org = Organization(slug="wf-org", name="Workflow Org", currency="MYR")
    db_session.add(org)
    db_session.flush()
    db_session.refresh(org)

    supplier = Supplier(
        org_id=org.id,
        display_name="Workflow Supplier",
        is_active=True,
    )
    db_session.add(supplier)
    db_session.flush()

    doc = Document(
        org_id=org.id,
        channel="upload",
        storage_path="/workspace/uploads/test.pdf",
        sha256="abc123",
        mime="application/pdf",
        received_at=datetime.now(),
    )
    db_session.add(doc)
    db_session.flush()
    db_session.refresh(doc)

    invoice = Invoice(
        org_id=org.id,
        document_id=doc.id,
        supplier_id=supplier.id,
        invoice_number="INV-WF-001",
        invoice_number_norm="INVWF001",
        invoice_date=date.today(),
        due_date=date.today() + timedelta(days=30),
        currency="MYR",
        total=Decimal("10000.00"),
        status="exception",
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.refresh(invoice)

    exception = ExceptionRecord(
        org_id=org.id,
        invoice_id=invoice.id,
        type="qty_mismatch",
        status="open",
        amount_at_risk=Decimal("4000.00"),
        reason="Invoice exceeds accepted quantity",
        assigned_role="manager",
        sla_due_at=datetime.utcnow() + timedelta(hours=24),
    )
    db_session.add(exception)
    db_session.commit()
    db_session.refresh(exception)

    return {
        "org": org,
        "supplier": supplier,
        "invoice": invoice,
        "exception": exception,
    }


def test_exception_approve_by_controller(db_session, workflow_setup):
    """Controller can approve an exception."""
    exc = workflow_setup["exception"]
    controller_id = uuid4()

    ea = perform_exception_action(
        db=db_session,
        exception=exc,
        actor_id=controller_id,
        actor_role="controller",
        action=ACTION_APPROVE,
        comment="Approved after review",
        pay_amount=10000.00,
        hold_amount=0.0,
    )

    assert ea.action == ACTION_APPROVE
    assert exc.status == "resolved"
    db_session.refresh(workflow_setup["invoice"])
    assert workflow_setup["invoice"].status == "approved"


def test_exception_reject(db_session, workflow_setup):
    """Reject action sets exception status to rejected and invoice to rejected."""
    exc = workflow_setup["exception"]
    inv = workflow_setup["invoice"]
    manager_id = uuid4()

    perform_exception_action(
        db=db_session,
        exception=exc,
        actor_id=manager_id,
        actor_role="manager",
        action=ACTION_REJECT,
        comment="Reject invoice",
    )

    assert exc.status == "rejected"
    assert inv.status == "rejected"


def test_clerk_cannot_approve_exception(db_session, workflow_setup):
    """Clerk role cannot approve financial exceptions."""
    exc = workflow_setup["exception"]

    with pytest.raises(ValueError, match="cannot approve"):
        perform_exception_action(
            db=db_session,
            exception=exc,
            actor_id=uuid4(),
            actor_role="clerk",
            action=ACTION_APPROVE,
        )


def test_manager_limit_enforced(db_session, workflow_setup):
    """Manager cannot approve amounts above limit."""
    exc = workflow_setup["exception"]

    with pytest.raises(ValueError, match="exceeds manager approval limit"):
        perform_exception_action(
            db=db_session,
            exception=exc,
            actor_id=uuid4(),
            actor_role="manager",
            action=ACTION_APPROVE,
            pay_amount=10000.00,  # Exceeds 5000 limit
        )


def test_segregation_of_duties(db_session, workflow_setup):
    """User cannot approve an exception assigned to themselves."""
    exc = workflow_setup["exception"]
    manager_id = uuid4()
    exc.assigned_to = manager_id
    db_session.commit()

    with pytest.raises(ValueError, match="Segregation of duties"):
        perform_exception_action(
            db=db_session,
            exception=exc,
            actor_id=manager_id,
            actor_role="manager",
            action=ACTION_APPROVE,
            pay_amount=100.00,
        )


def test_exception_escalate(db_session, workflow_setup):
    """Escalate action assigns to controller and updates status."""
    exc = workflow_setup["exception"]

    perform_exception_action(
        db=db_session,
        exception=exc,
        actor_id=uuid4(),
        actor_role="manager",
        action=ACTION_ESCALATE,
    )

    assert exc.status == "escalated"
    assert exc.assigned_role == "controller"


def test_payment_recorded_without_bank_transfer(db_session, workflow_setup):
    """Payment is recorded as tracking only, no bank execution."""
    inv = workflow_setup["invoice"]
    exc = workflow_setup["exception"]
    inv.status = "approved"
    exc.status = "resolved"  # Resolve exception first
    db_session.commit()

    payment = record_payment(
        db=db_session,
        invoice_id=inv.id,
        org_id=workflow_setup["org"].id,
        amount=10000.00,
        currency="MYR",
        method="bank_transfer",
        reference="TT-001",
        actor_id=None,
    )

    assert payment.id is not None
    assert payment.amount == Decimal("10000.00")
    # Invoice status updated to paid
    db_session.refresh(inv)
    assert inv.status == "paid"


def test_partial_payment_updates_status(db_session, workflow_setup):
    """Partial payment updates invoice status to partially_paid."""
    inv = workflow_setup["invoice"]
    exc = workflow_setup["exception"]
    inv.status = "approved"
    exc.status = "resolved"
    db_session.commit()

    record_payment(
        db=db_session,
        invoice_id=inv.id,
        org_id=workflow_setup["org"].id,
        amount=4000.00,
        method="bank_transfer",
    )

    db_session.refresh(inv)
    assert inv.status == "partially_paid"
    paid = get_invoice_payments_total(db_session, inv.id)
    assert paid == Decimal("4000.00")


def test_payment_blocked_by_open_exceptions(db_session, workflow_setup):
    """Cannot record payment when invoice has open exceptions."""
    inv = workflow_setup["invoice"]
    # Exception is open
    # Invoice is in 'exception' status, which also blocks payment
    with pytest.raises(ValueError, match="Cannot record payment"):
        record_payment(
            db=db_session,
            invoice_id=inv.id,
            org_id=workflow_setup["org"].id,
            amount=500.00,
        )


def test_payment_calendar(db_session, workflow_setup):
    """Payment calendar shows upcoming due invoices."""
    inv = workflow_setup["invoice"]
    inv.status = "approved"
    inv.due_date = date.today() + timedelta(days=5)
    db_session.commit()

    calendar = get_payment_calendar(db_session, workflow_setup["org"].id)
    assert len(calendar) >= 1
    assert calendar[0]["remaining"] == Decimal("10000.00")


def test_audit_log_integrity(db_session, workflow_setup):
    """Audit log is hash-chained and records all financial changes."""
    exc = workflow_setup["exception"]
    controller_id = uuid4()

    perform_exception_action(
        db=db_session,
        exception=exc,
        actor_id=controller_id,
        actor_role="controller",
        action=ACTION_APPROVE,
        comment="Audit test",
        pay_amount=6000.00,
    )

    logs = db_session.query(AuditLog).filter(AuditLog.org_id == workflow_setup["org"].id).all()
    assert len(logs) >= 1
    last_log = logs[-1]
    assert last_log.hash is not None
    assert last_log.actor_id == str(controller_id)
