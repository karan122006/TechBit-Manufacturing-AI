"""Regression tests for reported bugs — verify all 6 issues are fixed.

Bug 1: GET /invoices sorting by Invoice.received_at -> 500
Bug 2: status parameter shadowing FastAPI status module in payments API
Bug 3: Public registration granting admin role
Bug 4: Payments not checked against invoice total
Smaller 1: Duplicate file upload creating two documents
Smaller 2: Payments not checking invoice approval status
"""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice
from app.models.org import Organization
from app.models.payment import PaymentRecord
from app.models.supplier import Supplier
from app.api.deps import get_db
from app.services.documents import save_uploaded_file
from app.services.payments import record_payment
from sqlalchemy.orm import Session


@pytest.fixture
def test_client():
    from sqlalchemy.pool import StaticPool
    tmp_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=tmp_engine)
    Base.metadata.create_all(bind=tmp_engine)

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app), TestSession
    app.dependency_overrides.pop(get_db, None)


def _make_admin(client, TestSession, email="admin@bugtest.com"):
    r = client.post("/api/v1/auth/register", json={
        "email": email, "full_name": "Bug Tester", "password": "pass123", "role": "viewer"
    })
    assert r.status_code == 201
    # Elevate via direct DB for test purposes only
    db: Session = TestSession()
    from app.models.user import User
    user = db.query(User).filter(User.email == email).first()
    user.role = "admin"
    db.commit()
    uid = user.id
    db.close()

    r = client.post("/api/v1/auth/login", json={"email": email, "password": "pass123"})
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"org-{uuid4().hex[:8]}", "name": "Test Co"}, headers=headers)
    assert r.status_code == 201, r.text
    org = r.json()
    return headers, org, uid


def _make_invoice_in_db(TestSession, org_id, status="approved", total=Decimal("1000.00")):
    db: Session = TestSession()
    doc = Document(
        org_id=org_id,
        channel="upload",
        storage_path="/tmp/test.pdf",
        sha256=uuid4().hex,
        mime="application/pdf",
        received_at=datetime.utcnow(),
    )
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=org_id,
        document_id=doc.id,
        invoice_number=f"INV-{uuid4().hex[:8]}",
        invoice_number_norm="INVX",
        invoice_date=date.today(),
        currency="MYR",
        total=total,
        status=status,
    )
    db.add(inv)
    db.commit()
    inv_id = inv.id
    db.close()
    return inv_id


def test_bug1_list_invoices_does_not_crash(test_client):
    client, TestSession = test_client
    headers, org, _ = _make_admin(client, TestSession)
    import uuid
    _make_invoice_in_db(TestSession, uuid.UUID(org["id"]))

    r = client.get("/api/v1/invoices", headers=headers)
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)
    assert len(r.json()) >= 1


def test_bug2_payment_error_returns_400_not_500(test_client):
    client, TestSession = test_client
    headers, org, _ = _make_admin(client, TestSession)
    import uuid
    org_uuid = uuid.UUID(org["id"])
    inv_id = _make_invoice_in_db(TestSession, org_uuid, status="exception")

    r = client.post(
        f"/api/v1/payments?invoice_id={inv_id}&amount=500",
        json={},
        headers=headers,
    )
    # Must be a clean 400 with clear message, not 500 from status module shadowing
    assert r.status_code == 400, r.text
    assert "detail" in r.json()
    assert "Cannot record payment" in r.json()["detail"]


def test_bug3_public_registration_cannot_grant_admin(test_client):
    client, _ = test_client
    r = client.post("/api/v1/auth/register", json={
        "email": "attacker@evil.com",
        "full_name": "Attacker",
        "password": "pass123",
        "role": "admin",
    })
    assert r.status_code == 201
    assert r.json()["role"] == "viewer"  # Forced lowest privilege

    # Cannot create another admin either
    r2 = client.post("/api/v1/auth/register", json={
        "email": "attacker2@evil.com",
        "full_name": "Attacker 2",
        "password": "pass123",
        "role": "controller",
    })
    assert r2.json()["role"] == "viewer"


def test_bug3_unauthenticated_or_viewer_cannot_create_admin_users(test_client):
    client, _ = test_client
    # Public register a viewer
    client.post("/api/v1/auth/register", json={
        "email": "plain@user.com", "full_name": "Plain", "password": "pass123"
    })
    r = client.post("/api/v1/auth/login", json={"email": "plain@user.com", "password": "pass123"})
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # Viewer tries to create admin user -> must be 403
    r2 = client.post("/api/v1/users/", json={
        "email": "sneaky@admin.com", "full_name": "Sneaky", "password": "pass123", "role": "admin"
    }, headers=headers)
    assert r2.status_code == 403


def test_bug4_payment_exceeding_invoice_total_rejected(test_client):
    client, TestSession = test_client
    headers, org, _ = _make_admin(client, TestSession)
    import uuid
    org_uuid = uuid.UUID(org["id"])
    inv_id = _make_invoice_in_db(TestSession, org_uuid, status="approved", total=Decimal("1000.00"))

    r = client.post(
        f"/api/v1/payments?invoice_id={inv_id}&amount=999999",
        json={},
        headers=headers,
    )
    assert r.status_code == 400, r.text
    assert "exceeds remaining balance" in r.json()["detail"]

    # Valid partial payment works
    r2 = client.post(
        f"/api/v1/payments?invoice_id={inv_id}&amount=600",
        json={},
        headers=headers,
    )
    assert r2.status_code == 201, r2.text

    # Another payment that would exceed remaining 400 is rejected
    r3 = client.post(
        f"/api/v1/payments?invoice_id={inv_id}&amount=500",
        json={},
        headers=headers,
    )
    assert r3.status_code == 400, r3.text


def test_bug4_negative_or_zero_payment_rejected(test_client):
    client, TestSession = test_client
    headers, org, _ = _make_admin(client, TestSession)
    import uuid
    inv_id = _make_invoice_in_db(TestSession, uuid.UUID(org["id"]), status="approved")

    r = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=0", json={}, headers=headers)
    assert r.status_code == 400

    r2 = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=-50", json={}, headers=headers)
    assert r2.status_code == 400


def test_smaller2_unapproved_invoice_cannot_be_paid():
    from app.services.payments import record_payment
    tmp_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=tmp_engine)
    S = sessionmaker(bind=tmp_engine)
    db = S()

    org = Organization(slug="pay-test", name="Pay Test")
    db.add(org)
    db.flush()
    doc = Document(
        org_id=org.id, channel="upload", storage_path="/tmp/a.pdf",
        sha256="abc", mime="application/pdf", received_at=datetime.utcnow(),
    )
    db.add(doc)
    db.flush()

    for st in ("received", "exception", "awaiting_approval", "rejected"):
        inv = Invoice(
            org_id=org.id, document_id=doc.id, invoice_number=f"INV-{st}",
            invoice_number_norm="X", currency="MYR", total=Decimal("1000"),
            status=st,
        )
        db.add(inv)
        db.commit()

        with pytest.raises(ValueError, match="must be approved or partially_paid"):
            record_payment(db, inv.id, org.id, 100)
    db.close()


def test_smaller1_duplicate_upload_returns_same_document():
    tmp_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=tmp_engine)
    S = sessionmaker(bind=tmp_engine)
    db = S()

    org = Organization(slug="dup-doc-test", name="Dup Doc Test")
    db.add(org)
    db.flush()

    content = b"%PDF-1.4 identical file bytes"
    d1 = save_uploaded_file(db, org.id, "inv.pdf", "application/pdf", content)
    d2 = save_uploaded_file(db, org.id, "inv_copy.pdf", "application/pdf", content)

    assert d1.id == d2.id  # Same document returned — no duplicate created
    count = db.query(Document).filter(Document.org_id == org.id).count()
    assert count == 1
    db.close()
