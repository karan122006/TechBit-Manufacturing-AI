"""Stage 2 Task 1 tests — close the one-click approval loophole.

Rules under test:
  - POST /invoices/{id}/approve refuses while ANY non-terminal exception (open/escalated/etc.) exists
    and never resolves exceptions itself.
  - duplicate_invoice exceptions cannot be approved normally; manager cannot approve them at all.
    They are resolved only by rejecting the invoice OR by controller/admin marking 'not a duplicate'
    with a required non-empty comment.
  - Manager RM5,000 limit applies to the invoice total (not only exception amount).
  - Approval via /invoices/{id}/approve succeeds once all exceptions are resolved via the exceptions endpoint.
  - Segregation-of-duties is enforced on exception resolution.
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
from app.models.org import Organization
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
    yield client, S
    app.dependency_overrides.pop(get_db, None)


def _make_org_user(client, S, role="admin", email=None):
    email = email or f"{role}-{uuid4().hex[:8]}@test.com"
    r = client.post("/api/v1/auth/register", json={"email": email, "full_name": role.title(), "password": "pass1234"})
    assert r.status_code in (200, 201), r.text
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    slug = f"org-{uuid4().hex[:8]}"
    r = client.post("/api/v1/orgs/", json={"slug": slug, "name": f"Org {slug}"}, headers=headers)
    org_id = r.json()["id"]

    db = S()
    u = db.query(User).filter(User.email == email).first()
    u.role = role
    # Ensure single membership in this org with desired role
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=UUID(org_id), role=role))
    db.commit()
    uid = u.id
    db.close()
    return headers, org_id, uid


def _make_invoice(S, org_id, total=Decimal("2000.00"), status="exception", inv_num=None):
    db = S()
    oid = UUID(org_id)
    doc = Document(org_id=oid, channel="upload", storage_path="/tmp/t1.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now(timezone.utc))
    db.add(doc)
    db.flush()
    num = inv_num or f"INV-{uuid4().hex[:6]}"
    from app.models.supplier import Supplier
    sup = db.query(Supplier).filter(Supplier.org_id == oid).first()
    if sup is None:
        sup = Supplier(org_id=oid, display_name="Linked Supplier Sdn Bhd", is_active=True)
        db.add(sup)
        db.flush()
    inv = Invoice(
        org_id=oid, supplier_id=sup.id, document_id=doc.id, invoice_number=num, invoice_number_norm=num.replace("-", ""),
        invoice_date=date.today(), due_date=date.today() + timedelta(days=30), currency="MYR",
        subtotal=total, tax=Decimal("0"), total=total, status=status, gate_passed=False,
    )
    db.add(inv)
    db.commit()
    iid = inv.id
    db.close()
    return str(iid)


def _add_exc(S, org_id, inv_id, exc_type="price_mismatch", status="open", risk=Decimal("100"), assigned_to=None):
    db = S()
    e = ExceptionRecord(
        org_id=UUID(org_id), invoice_id=UUID(inv_id), type=exc_type, status=status,
        amount_at_risk=float(risk), reason=f"Test {exc_type}", assigned_role="manager",
        assigned_to=assigned_to, sla_due_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(e)
    db.commit()
    eid = str(e.id)
    db.close()
    return eid


def _get_inv(S, inv_id):
    db = S()
    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    st, dup = inv.status, inv.duplicate_of
    db.close()
    return st, dup


def _get_exc_status(S, eid):
    db = S()
    st = db.query(ExceptionRecord.status).filter(ExceptionRecord.id == UUID(eid)).scalar()
    db.close()
    return st


def test_approve_refused_with_open_exception_and_does_not_resolve_it(env):
    client, S = env
    headers, org_id, _ = _make_org_user(client, S, "admin")
    inv_id = _make_invoice(S, org_id, Decimal("1000"), status="awaiting_approval")
    eid = _add_exc(S, org_id, inv_id, "price_mismatch", "open")

    r = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers)
    assert r.status_code >= 400, f"Should refuse approval with open exception, got {r.status_code}: {r.text}"
    assert _get_inv(S, inv_id)[0] != "approved"
    assert _get_exc_status(S, eid) == "open", "Endpoint must not resolve exceptions itself"


def test_approve_refused_with_escalated_exception(env):
    client, S = env
    headers, org_id, _ = _make_org_user(client, S, "admin")
    inv_id = _make_invoice(S, org_id, Decimal("1000"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "qty_mismatch", "escalated")

    r = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers)
    assert r.status_code >= 400
    assert _get_exc_status(S, eid) == "escalated"
    assert _get_inv(S, inv_id)[0] != "approved"


def test_manager_cannot_approve_duplicate_exception(env):
    client, S = env
    mgr_headers, org_id, _ = _make_org_user(client, S, "manager")
    inv_id = _make_invoice(S, org_id, Decimal("1000"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "duplicate_invoice", "open", Decimal("1000"))

    # Normal exception approve must NOT approve a duplicate
    r = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve&pay_amount=1000", json={}, headers=mgr_headers)
    assert r.status_code >= 400, f"Manager must not approve duplicate, got {r.status_code}"
    assert _get_exc_status(S, eid) == "open"
    assert _get_inv(S, inv_id)[0] != "approved"

    # Manager also cannot mark not_duplicate
    r2 = client.post(f"/api/v1/exceptions/{eid}/actions?action=not_duplicate&comment=checked", json={}, headers=mgr_headers)
    assert r2.status_code >= 400
    assert _get_exc_status(S, eid) == "open"

    # Invoice-level approve also refused
    r3 = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=mgr_headers)
    assert r3.status_code >= 400
    assert _get_inv(S, inv_id)[0] != "approved"


def test_duplicate_not_duplicate_requires_comment_and_controller_admin_role(env):
    client, S = env
    ctrl_headers, org_id, _ = _make_org_user(client, S, "controller")
    inv_id = _make_invoice(S, org_id, Decimal("1500"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "duplicate_invoice", "open", Decimal("1500"))

    # Missing comment -> refused even for controller
    r1 = client.post(f"/api/v1/exceptions/{eid}/actions?action=not_duplicate", json={}, headers=ctrl_headers)
    assert r1.status_code >= 400
    r2 = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve", json={}, headers=ctrl_headers)
    assert r2.status_code >= 400, "Approve action on duplicate without comment must also be refused"
    assert _get_exc_status(S, eid) == "open"

    # Valid controller not_duplicate with comment
    r3 = client.post(
        f"/api/v1/exceptions/{eid}/actions",
        json={}, params={"action": "not_duplicate", "comment": "Verified with supplier: separate delivery, credit memo applied"},
        headers=ctrl_headers,
    )
    assert r3.status_code == 200, r3.text
    assert _get_exc_status(S, eid) == "resolved"
    assert _get_inv(S, inv_id)[1] is None, "duplicate_of link should be cleared when marked not a duplicate"


def test_duplicate_resolved_by_rejecting_invoice(env):
    client, S = env
    ctrl_headers, org_id, _ = _make_org_user(client, S, "controller")
    inv_id = _make_invoice(S, org_id, Decimal("1500"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "duplicate_invoice", "open", Decimal("1500"))

    r = client.post(f"/api/v1/exceptions/{eid}/actions?action=reject&comment=duplicate%20invoice", json={}, headers=ctrl_headers)
    assert r.status_code == 200, r.text
    assert _get_inv(S, inv_id)[0] == "rejected"
    # Rejected invoice cannot later be approved via one-click approve
    r_app = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=ctrl_headers)
    assert r_app.status_code >= 400
    assert _get_inv(S, inv_id)[0] == "rejected"


def test_manager_limit_applies_to_invoice_total(env):
    client, S = env
    mgr_headers, org_id, _ = _make_org_user(client, S, "manager")
    # Invoice total RM 8,000 (> RM 5,000 manager limit) with tiny RM 50 exception amount
    inv_id = _make_invoice(S, org_id, Decimal("8000"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "price_mismatch", "open", Decimal("50"))

    # Passing small pay_amount must NOT bypass invoice-total limit
    r = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve&pay_amount=50", json={}, headers=mgr_headers)
    assert r.status_code >= 400, f"Manager bypassed invoice total limit: {r.text}"
    assert _get_exc_status(S, eid) == "open"

    # Direct invoice approve by manager above RM5,000 also refused
    clean_inv = _make_invoice(S, org_id, Decimal("8000"), status="awaiting_approval")
    r2 = client.post(f"/api/v1/invoices/{clean_inv}/approve", json={}, headers=mgr_headers)
    assert r2.status_code >= 400
    assert _get_inv(S, clean_inv)[0] != "approved"


def test_segregation_of_duties_blocks_self_assigned_exception_approval(env):
    client, S = env
    mgr_headers, org_id, mgr_uid = _make_org_user(client, S, "manager")
    inv_id = _make_invoice(S, org_id, Decimal("2000"), status="exception")
    eid = _add_exc(S, org_id, inv_id, "price_mismatch", "open", Decimal("200"), assigned_to=mgr_uid)

    r = client.post(f"/api/v1/exceptions/{eid}/actions?action=approve", json={}, headers=mgr_headers)
    assert r.status_code >= 400, f"SoD violated: user approved self-assigned exception: {r.text}"
    assert _get_exc_status(S, eid) == "open"
    assert _get_inv(S, inv_id)[0] != "approved"


def test_approval_works_once_all_exceptions_resolved(env):
    client, S = env
    admin_headers, org_id, _ = _make_org_user(client, S, "admin")
    inv_id = _make_invoice(S, org_id, Decimal("2000"), status="exception")
    e1 = _add_exc(S, org_id, inv_id, "price_mismatch", "open", Decimal("50"))
    e2 = _add_exc(S, org_id, inv_id, "qty_mismatch", "open", Decimal("30"))

    # Refused before any resolved
    r0 = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=admin_headers)
    assert r0.status_code >= 400

    # Resolve only first via exceptions endpoint -> still refused
    r1 = client.post(f"/api/v1/exceptions/{e1}/actions?action=approve&comment=price%20ok", json={}, headers=admin_headers)
    assert r1.status_code == 200, r1.text
    assert _get_inv(S, inv_id)[0] != "approved", "Invoice must not be approved while another exception is still open"
    r_mid = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=admin_headers)
    assert r_mid.status_code >= 400

    # Resolve second -> then invoice approve works
    r2 = client.post(f"/api/v1/exceptions/{e2}/actions?action=approve&comment=qty%20ok", json={}, headers=admin_headers)
    assert r2.status_code == 200, r2.text
    r_final = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=admin_headers)
    assert r_final.status_code == 200, f"Approval should work once all resolved: {r_final.text}"
    assert r_final.json()["status"] == "approved"
    assert _get_inv(S, inv_id)[0] == "approved"
