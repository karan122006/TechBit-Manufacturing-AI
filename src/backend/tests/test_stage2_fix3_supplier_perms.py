"""Item 3 tests — unknown_supplier / supplier_mismatch resolution permissions & editor SoD.

  - Resolvable only by controller/admin.
  - Never resolvable by the person who edited supplier_name on that invoice (even controller/admin).
"""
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
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice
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
    client.post("/api/v1/auth/register", json={"email": "root@fix3.com", "full_name": "Root", "password": "pass1234"})
    rtok = client.post("/api/v1/auth/login", json={"email": "root@fix3.com", "password": "pass1234"}).json()["access_token"]
    rh = {"Authorization": f"Bearer {rtok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"f3-{uuid4().hex[:8]}", "name": "Perm Org"}, headers=rh)
    org_id = UUID(r.json()["id"])

    db = S()
    root_u = db.query(User).filter(User.email == "root@fix3.com").first()
    root_u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == root_u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=root_u.id, org_id=org_id, role="admin"))
    sup = Supplier(org_id=org_id, display_name="Sinar Elektronik Sdn Bhd", sst_number="W10-1808-10000002", is_active=True)
    db.add(sup)
    db.flush()
    po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-PERM-300", status="issued", ordered_at=date(2026, 12, 1), currency="MYR", total_amount=Decimal("1000"))
    db.add(po)
    db.commit()
    ids = {"org_id": org_id, "sup_id": sup.id, "po_id": po.id, "admin_headers": rh, "root_uid": root_u.id}
    db.close()

    yield client, S, ids
    app.dependency_overrides.pop(get_db, None)


def _role_user(client, S, org_id, role):
    email = f"{role}-{uuid4().hex[:6]}@fix3.com"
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


def _inv_and_exc(S, ids, exc_type, reason="Test supplier exception"):
    db = S()
    doc = Document(org_id=ids["org_id"], channel="upload", storage_path="/tmp/f3.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now(timezone.utc))
    db.add(doc)
    db.flush()
    num = f"INV-{uuid4().hex[:6]}"
    inv = Invoice(
        org_id=ids["org_id"], document_id=doc.id, supplier_id=ids["sup_id"], po_id=ids["po_id"],
        invoice_number=num, invoice_number_norm=num.replace("-", ""), invoice_date=date(2026, 12, 1),
        currency="MYR", subtotal=Decimal("1000"), tax=Decimal("0"), total=Decimal("1000"), status="exception",
    )
    db.add(inv)
    db.flush()
    e = ExceptionRecord(
        org_id=ids["org_id"], invoice_id=inv.id, type=exc_type, status="open",
        amount_at_risk=1000.0, reason=reason, assigned_role="controller",
        sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(e)
    db.commit()
    iid, eid = str(inv.id), str(e.id)
    db.close()
    return iid, eid


@pytest.mark.parametrize("exc_type", ["unknown_supplier", "supplier_mismatch"])
@pytest.mark.parametrize("role", ["viewer", "clerk", "manager"])
def test_non_controller_admin_cannot_resolve_supplier_exceptions(env, exc_type, role):
    client, S, ids = env
    _, eid = _inv_and_exc(S, ids, exc_type)
    hdrs, _ = _role_user(client, S, ids["org_id"], role)

    r = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve", json={}, headers=hdrs)
    assert r.status_code >= 400, f"{role} resolved {exc_type}: {r.status_code} {r.text}"

    # Also cannot close by rejecting or not_duplicate
    r_rej = client.post(f"/api/v1/exceptions/{eid}/actions?action=reject", json={}, headers=hdrs)
    assert r_rej.status_code >= 400

    db = S()
    st = db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar()
    db.close()
    assert st == "open"


@pytest.mark.parametrize("exc_type", ["unknown_supplier", "supplier_mismatch"])
def test_controller_and_admin_can_resolve_if_not_editor(env, exc_type):
    client, S, ids = env
    _, eid = _inv_and_exc(S, ids, exc_type)
    ctrl_hdrs, _ = _role_user(client, S, ids["org_id"], "controller")
    adm_hdrs, _ = _role_user(client, S, ids["org_id"], "admin")

    r1 = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve&comment=verified", json={}, headers=ctrl_hdrs)
    assert r1.status_code == 200, r1.text
    db = S()
    assert db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar() == "resolved"
    db.close()

    # Second one resolved by admin
    _, eid2 = _inv_and_exc(S, ids, exc_type)
    r2 = client.post(f"/api/v1/exceptions/{eid2}/actions?action=approve&comment=verified%20by%20admin", json={}, headers=adm_hdrs)
    assert r2.status_code == 200, r2.text


@pytest.mark.parametrize("exc_type", ["unknown_supplier", "supplier_mismatch"])
def test_supplier_field_editor_cannot_resolve_even_as_admin_or_controller(env, exc_type):
    client, S, ids = env
    inv_id, eid = _inv_and_exc(S, ids, exc_type)

    # Two privileged users: admin (editor) and controller (non-editor)
    adm_hdrs, adm_uid = _role_user(client, S, ids["org_id"], "admin")
    ctrl_hdrs, _ = _role_user(client, S, ids["org_id"], "controller")

    # Admin edits supplier_name on that invoice (keeps exception open)
    r_edit = client.put(f"/api/v1/invoices/{inv_id}/fields/supplier_name?value=Sinar%20Elektronik%20Sdn%20Bhd", json={}, headers=adm_hdrs)
    assert r_edit.status_code == 200, r_edit.text

    # Verify exception is still open after edit
    db = S()
    assert db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar() == "open"
    db.close()

    # Editor admin CANNOT resolve it
    r_self = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve&comment=self%20approved", json={}, headers=adm_hdrs)
    assert r_self.status_code >= 400, f"Editor was allowed to resolve {exc_type}: {r_self.text}"

    db = S()
    assert db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar() == "open"
    db.close()

    # Non-editor controller CAN resolve it
    r_other = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve&comment=independently%20verified", json={}, headers=ctrl_hdrs)
    assert r_other.status_code == 200, r_other.text
    db = S()
    assert db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar() == "resolved"
    db.close()


def test_service_level_check_approval_permission_enforces_editor_sod(env):
    from app.services.exceptions import check_approval_permission, perform_exception_action

    client, S, ids = env
    inv_id, eid = _inv_and_exc(S, ids, "unknown_supplier")
    editor_uid = uuid4()

    # Simulate a recorded human supplier_name edit by editor_uid
    db = S()
    from app.models.invoice import InvoiceField
    db.add(InvoiceField(
        invoice_id=UUID(inv_id), field="supplier_name", value="Syner Elektronik Sdn Bhd",
        confidence=Decimal("1.0"), source="human", version=1, set_by=editor_uid, validation_status="validated",
    ))
    db.commit()

    allowed, msg = check_approval_permission(db, db.query(ExceptionRecord).filter(ExceptionRecord.id == UUID(eid)).first(), editor_uid, "admin", "approve")
    assert allowed is False, f"Direct check_approval_permission allowed editor: {msg}"

    with pytest.raises(ValueError):
        perform_exception_action(
            db=db, exception=db.query(ExceptionRecord).filter(ExceptionRecord.id == UUID(eid)).first(),
            actor_id=editor_uid, actor_role="admin", action="approve",
        )
    db.close()
