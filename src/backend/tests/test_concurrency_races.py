"""Races between simultaneous requests, forced with two real connections to a file database.

Each test pauses both requests right after they read the value they decide on. Without the row
lock both read the same state and both write; with it the second waits and sees the first.
"""
import threading
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.services.payments as payments
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.payment import PaymentRecord
from app.models.supplier import Supplier
from app.services.audit import create_audit_entry


@pytest.fixture
def file_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}", connect_args={"check_same_thread": False, "timeout": 15})
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = S()
    org = Organization(slug=f"race-{uuid4().hex[:6]}", name="Race Sdn Bhd")
    db.add(org); db.flush()
    sup = Supplier(org_id=org.id, display_name="Sinar Elektronik Sdn Bhd", is_active=True)
    db.add(sup); db.flush()
    inv = Invoice(document_id=uuid4(), org_id=org.id, supplier_id=sup.id, invoice_number="INV-RACE-1",
                  invoice_number_norm="INVRACE1", invoice_date=date(2026, 12, 20), currency="MYR",
                  subtotal=Decimal("1000.00"), tax=Decimal("0"), total=Decimal("1000.00"), status="approved")
    db.add(inv); db.commit()
    ids = (org.id, inv.id)
    db.close()
    yield S, ids
    engine.dispose()


def _run_together(fns):
    errors = []

    def wrap(fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - collected for assertions
            errors.append(e)

    threads = [threading.Thread(target=wrap, args=(f,)) for f in fns]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return errors


def test_two_simultaneous_payments_cannot_overpay(file_db, monkeypatch):
    S, (org_id, inv_id) = file_db
    barrier = threading.Barrier(2)
    real_total = payments.get_invoice_payments_total

    def paused_total(db, invoice_id):
        out = real_total(db, invoice_id)
        try:
            barrier.wait(timeout=1.5)   # both requests have read the balance (old code) ...
        except threading.BrokenBarrierError:
            pass                        # ... or the other is waiting on the lock (new code)
        return out

    monkeypatch.setattr(payments, "get_invoice_payments_total", paused_total)

    def pay():
        db = S()
        try:
            payments.record_payment(db, inv_id, org_id, 600)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    errors = _run_together([pay, pay])
    db = S()
    paid = sum(Decimal(str(p.amount)) for p in db.query(PaymentRecord).filter(PaymentRecord.invoice_id == inv_id))
    db.close()
    assert paid <= Decimal("1000.00"), f"overpaid: {paid}"
    assert len(errors) == 1 and "exceeds remaining balance" in str(errors[0])


def test_simultaneous_audit_entries_keep_one_chain(file_db, monkeypatch):
    import app.services.audit as audit
    S, (org_id, inv_id) = file_db
    barrier = threading.Barrier(2)
    real_last = audit.get_last_audit_hash

    def paused_last(db, oid):
        out = real_last(db, oid)
        try:
            barrier.wait(timeout=1.5)
        except threading.BrokenBarrierError:
            pass
        return out

    monkeypatch.setattr(audit, "get_last_audit_hash", paused_last)

    def write(n):
        def go():
            db = S()
            try:
                create_audit_entry(db, org_id, "user", f"test.action{n}", "invoice", str(inv_id))
                db.commit()
            finally:
                db.close()
        return go

    assert not _run_together([write(1), write(2)])
    db = S()
    rows = db.query(AuditLog).filter(AuditLog.org_id == org_id).order_by(AuditLog.id).all()
    db.close()
    assert len(rows) == 2
    assert rows[1].prev_hash == rows[0].hash, "audit chain forked"
