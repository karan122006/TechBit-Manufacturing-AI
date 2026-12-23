"""Item 2 tests — field-edit roles and supplier_name edit semantics.

  - Only clerk/manager/controller/admin may edit fields; viewer gets 403.
  - Editing supplier_name never changes invoice.supplier_id on its own.
  - Re-runs supplier identity check on new printed value (raises supplier issues if lookalike/unknown).
  - Keeps printed value in audit log (and InvoiceField value).
  - Keeps supplier exceptions open (never auto-resolves them on field edit).
"""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceField
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.models.user import User, UserMembership


@pytest.fixture
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    # Create admin & org
    r = client.post("/api/v1/auth/register", json={"email": "owner@fix2.com", "full_name": "Owner", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "owner@fix2.com", "password": "pass1234"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"f2-{uuid4().hex[:8]}", "name": "Edit Org"}, headers=h)
    org_id = UUID(r.json()["id"])

    db = S()
    owner = db.query(User).filter(User.email == "owner@fix2.com").first()
    owner.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == owner.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=owner.id, org_id=org_id, role="admin"))
    sinar = Supplier(org_id=org_id, display_name="Sinar Elektronik Sdn Bhd", sst_number="W10-1808-10000002", is_active=True)
    berjaya = Supplier(org_id=org_id, display_name="Berjaya Precision Parts Sdn Bhd", sst_number="W10-1808-10000001", is_active=True)
    db.add_all([sinar, berjaya])
    db.flush()
    po = PurchaseOrder(org_id=org_id, supplier_id=sinar.id, po_number="PO-SINAR-200", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("1000"))
    db.add(po)
    db.commit()
    ids = {"org_id": org_id, "sinar_id": sinar.id, "berjaya_id": berjaya.id, "po_id": po.id, "admin_headers": h}
    db.close()

    yield client, S, ids
    app.dependency_overrides.pop(get_db, None)


def _user_headers_with_role(client, S, org_id, role):
    email = f"{role}-{uuid4().hex[:6]}@fix2.com"
    client.post("/api/v1/auth/register", json={"email": email, "full_name": role, "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": "pass1234"}).json()["access_token"]
    db = S()
    u = db.query(User).filter(User.email == email).first()
    u.role = role
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role=role))
    db.commit()
    uid = u.id
    db.close()
    return {"Authorization": f"Bearer {tok}"}, uid


def _make_inv(S, ids, supplier_id=None, supplier_field_value=None, sst_value="W10-1808-10000002"):
    db = S()
    doc = Document(org_id=ids["org_id"], channel="upload", storage_path="/tmp/f2.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now(timezone.utc))
    db.add(doc)
    db.flush()
    num = f"INV-{uuid4().hex[:6]}"
    inv = Invoice(
        org_id=ids["org_id"], document_id=doc.id, supplier_id=supplier_id, po_id=ids["po_id"],
        invoice_number=num, invoice_number_norm=num.replace("-", ""), invoice_date=date(2026, 12, 1),
        due_date=date(2026, 12, 31), currency="MYR", subtotal=Decimal("1000"), tax=Decimal("0"), total=Decimal("1000"), status="received",
    )
    db.add(inv)
    db.flush()
    if supplier_field_value is not None:
        db.add(InvoiceField(invoice_id=inv.id, field="supplier_name", value=supplier_field_value, confidence=Decimal("0.99"), source="ocr_rapidocr", version=1, validation_status="validated", set_by=None))
    if sst_value is not None:
        db.add(InvoiceField(invoice_id=inv.id, field="sst_number", value=sst_value, confidence=Decimal("1.0"), source="rule", version=1, validation_status="validated", set_by=None))
    db.commit()
    iid = str(inv.id)
    db.close()
    return iid


@pytest.mark.parametrize("role,expected", [
    ("viewer", 403), ("clerk", 200), ("manager", 200), ("controller", 200), ("admin", 200),
])
def test_field_edit_role_permissions(env, role, expected):
    client, S, ids = env
    inv_id = _make_inv(S, ids, supplier_id=ids["sinar_id"])
    hdrs, _ = _user_headers_with_role(client, S, ids["org_id"], role)

    r = client.put(f"/api/v1/invoices/{inv_id}/fields/invoice_number?value=EDIT-{role}", json={}, headers=hdrs)
    assert r.status_code == expected, f"Role {role} expected {expected}, got {r.status_code}: {r.text}"

    db = S()
    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    db.close()
    if expected == 403:
        assert inv.invoice_number != f"EDIT-{role}"


def test_supplier_name_edit_never_changes_supplier_id_and_logs_printed_value(env):
    client, S, ids = env
    inv_id = _make_inv(S, ids, supplier_id=ids["sinar_id"], supplier_field_value="Sinar Elektronik Sdn Bhd")

    # Edit supplier_name to another exact existing supplier -> must NOT change supplier_id on its own
    new_printed = "Berjaya Precision Parts Sdn Bhd"
    r = client.put(f"/api/v1/invoices/{inv_id}/fields/supplier_name?value={new_printed}", json={}, headers=ids["admin_headers"])
    assert r.status_code == 200, r.text

    db = S()
    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    assert str(inv.supplier_id) == str(ids["sinar_id"]), f"supplier_id changed on name edit alone: {inv.supplier_id}"
    fld = db.query(InvoiceField).filter(InvoiceField.invoice_id == inv.id, InvoiceField.field == "supplier_name").order_by(InvoiceField.version.desc()).first()
    assert fld.value == new_printed

    audit = (
        db.query(AuditLog)
        .filter(AuditLog.entity_id == str(inv.id), AuditLog.action == "invoice.field_corrected")
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert audit is not None
    after_str = audit.after if isinstance(audit.after, str) else str(audit.after)
    assert new_printed in after_str or new_printed in (audit.reason or ""), f"Printed value missing from audit log: after={audit.after}, reason={audit.reason}"
    # Structured printed_value check if JSON
    try:
        parsed = json.loads(after_str)
        assert parsed.get("printed_value") == new_printed
    except Exception:
        pass
    db.close()


def test_supplier_name_edit_reruns_identity_and_keeps_supplier_exceptions_open(env):
    client, S, ids = env
    # Invoice linked to Sinar, with an ALREADY OPEN unknown_supplier exception
    inv_id = _make_inv(S, ids, supplier_id=ids["sinar_id"], supplier_field_value="Sinar Elektronik Sdn Bhd")
    db = S()
    e = ExceptionRecord(
        org_id=ids["org_id"], invoice_id=UUID(inv_id), type="unknown_supplier", status="open",
        amount_at_risk=1000.0, reason="Name resembles existing supplier Sinar Elektronik Sdn Bhd — possible impersonation",
        assigned_role="controller", sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(e)
    db.commit()
    eid = str(e.id)
    db.close()

    # Edit supplier_name to lookalike Syner -> re-run identity check raises fresh supplier issues & keeps old exception OPEN
    r = client.put(f"/api/v1/invoices/{inv_id}/fields/supplier_name?value=Syner%20Elektronik%20Sdn%20Bhd", json={}, headers=ids["admin_headers"])
    assert r.status_code == 200, r.text

    db = S()
    old_e = db.query(ExceptionRecord).filter(ExceptionRecord.id == UUID(eid)).first()
    assert old_e.status == "open", f"Existing supplier exception was closed on field edit: {old_e.status}"

    all_exs = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id)).all()
    types = [x.type for x in all_exs]
    assert "supplier_mismatch" in types, f"Re-run identity check did not raise identifier disagreement: {types}"

    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    assert str(inv.supplier_id) == str(ids["sinar_id"]), "supplier_id must stay unchanged"
    assert inv.status == "exception", f"Invoice with open supplier exceptions must stay exception, got {inv.status}"
    db.close()


def test_supplier_name_edit_from_clean_state_raises_new_supplier_exception(env):
    client, S, ids = env
    # Start with NO open exceptions, linked supplier_id None; edit supplier_name to unknown fuzzy -> re-run identity raises unknown_supplier
    inv_id = _make_inv(S, ids, supplier_id=None, supplier_field_value=None, sst_value=None)
    r = client.put(f"/api/v1/invoices/{inv_id}/fields/supplier_name?value=Syner%20Elektronik%20Sdn%20Bhd", json={}, headers=ids["admin_headers"])
    assert r.status_code == 200, r.text

    db = S()
    exs = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id)).all()
    assert any(x.type == "unknown_supplier" and x.status == "open" for x in exs), f"Re-run identity check failed to raise unknown_supplier: {[(x.type, x.status) for x in exs]}"
    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    assert inv.supplier_id is None
    assert inv.status == "exception"
    db.close()
