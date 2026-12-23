"""Stage 2 Task 6 tests — housekeeping:
  - obsolete extraction_providers tests/imports guard (already removed; guard against reintroduction)
  - Logout stores token jti in SQLite and rejects the logged-out token on subsequent requests
  - Account locks for 15 minutes after 5 failed logins (and unlocks after expiry)
  - Exception list supports invoice_id / type filters and returns reason; invoice detail exposes reasons
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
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
from app.models.user import User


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


def _reg_login_org(client, email="u@t6.com", password="pass12345"):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Test", "password": password})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.post("/api/v1/orgs/", json={"slug": f"o-{uuid4().hex[:8]}", "name": "Org T6"}, headers=h)
    return tok, h


def test_logout_persists_jti_and_rejects_logged_out_token(env):
    client, S = env
    tok, h = _reg_login_org(client, "logoutuser@t6.com")

    from app.services.auth import decode_access_token
    payload = decode_access_token(tok)
    assert payload and payload.get("jti"), f"Issued token must contain jti claim: {payload}"

    assert client.get("/api/v1/auth/me", headers=h).status_code == 200
    r_lo = client.post("/api/v1/auth/logout", headers=h)
    assert r_lo.status_code == 200, r_lo.text

    # Same token must now be rejected on protected endpoints
    me_after = client.get("/api/v1/auth/me", headers=h)
    assert me_after.status_code == 401, f"Logged-out token still accepted: {me_after.status_code}"
    inv_after = client.get("/api/v1/invoices", headers=h)
    assert inv_after.status_code == 401

    # Verify jti stored in SQLite DB (table revoked_tokens via SQLAlchemy inspector or raw sqlite)
    from sqlalchemy import text
    db = S()
    tables = {r[0] for r in db.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
    assert "revoked_tokens" in tables, f"revoked_tokens table missing: {tables}"
    jti = payload["jti"]
    cnt = db.execute(text("SELECT COUNT(*) FROM revoked_tokens WHERE jti = :j"), {"j": jti}).scalar()
    assert cnt == 1, "Logged-out jti must be persisted in SQLite revoked_tokens table"
    db.close()

    # A different login session for the same user still works (only this jti revoked)
    tok2 = client.post("/api/v1/auth/login", json={"email": "logoutuser@t6.com", "password": "pass12345"}).json()["access_token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 200


def test_account_locked_for_15_minutes_after_5_failed_logins(env):
    client, S = env
    _reg_login_org(client, "locktarget@t6.com", password="right-password-1")

    # 5 failed logins
    for i in range(5):
        rf = client.post("/api/v1/auth/login", json={"email": "locktarget@t6.com", "password": "wrong-pass"})
        assert rf.status_code in (401, 403, 423, 429), f"Failed login {i+1} unexpected status {rf.status_code}"

    # 6th attempt with CORRECT password must fail because account is locked
    r_locked = client.post("/api/v1/auth/login", json={"email": "locktarget@t6.com", "password": "right-password-1"})
    assert r_locked.status_code in (401, 403, 423, 429), f"Locked account still logged in: {r_locked.status_code}"
    detail = str(r_locked.json().get("detail", "")).lower()
    assert "lock" in detail, f"Expected lock reason in detail, got {detail}"

    # Check locked_until is ~15 minutes ahead in DB
    db = S()
    u = db.query(User).filter(User.email == "locktarget@t6.com").first()
    lu = getattr(u, "locked_until", None)
    assert lu is not None, "locked_until not stored on user"
    if lu.tzinfo is None:
        lu = lu.replace(tzinfo=timezone.utc)
    mins = (lu - datetime.now(timezone.utc)).total_seconds() / 60.0
    assert 13.0 <= mins <= 16.0, f"Lock duration expected ~15 min, got {mins:.1f} min"

    # Simulate lock expiry -> correct login succeeds again and counters reset
    u.locked_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    db.close()

    r_after = client.post("/api/v1/auth/login", json={"email": "locktarget@t6.com", "password": "right-password-1"})
    assert r_after.status_code == 200, f"Login should succeed after lock expiry: {r_after.text}"


def test_exception_invoice_filter_type_alias_and_reasons_in_invoice_detail(env):
    client, S = env
    _, h = _reg_login_org(client, "excreasons@t6.com")
    # Create org & get org_id from memberships via /orgs/
    orgs = client.get("/api/v1/orgs/", headers=h).json()
    org_id = UUID(orgs[0]["id"])

    db = S()
    doc = Document(org_id=org_id, channel="upload", storage_path="/tmp/t6.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now(timezone.utc))
    db.add(doc)
    db.flush()
    inv = Invoice(org_id=org_id, document_id=doc.id, invoice_number="INV-T6-1", invoice_number_norm="INVT61", invoice_date=datetime.now(timezone.utc).date(), currency="MYR", total=Decimal("500"), subtotal=Decimal("500"), status="exception")
    inv2 = Invoice(org_id=org_id, document_id=doc.id, invoice_number="INV-T6-2", invoice_number_norm="INVT62", invoice_date=datetime.now(timezone.utc).date(), currency="MYR", total=Decimal("500"), subtotal=Decimal("500"), status="exception")
    db.add_all([inv, inv2])
    db.flush()

    e1 = ExceptionRecord(
        org_id=org_id, invoice_id=inv.id, type="unknown_supplier", status="open",
        amount_at_risk=500.0, reason="Name resembles existing supplier Sinar Elektronik Sdn Bhd — possible impersonation",
        assigned_role="controller", sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    e2 = ExceptionRecord(
        org_id=org_id, invoice_id=inv2.id, type="bank_detail_change", status="open",
        amount_at_risk=500.0, reason="Bank account on invoice differs from stored supplier bank fingerprint",
        assigned_role="controller", sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add_all([e1, e2])
    db.commit()
    inv_id = str(inv.id)
    db.close()

    # Filter by invoice_id query param
    r_f = client.get(f"/api/v1/exceptions?invoice_id={inv_id}", headers=h)
    assert r_f.status_code == 200
    body = r_f.json()
    assert len(body) == 1 and body[0]["invoice_id"] == inv_id, f"invoice_id filter not working: {body}"
    assert "impersonation" in body[0]["reason"]

    # Filter by type alias query param
    r_t = client.get("/api/v1/exceptions?type=bank_detail_change", headers=h)
    assert r_t.status_code == 200
    assert len(r_t.json()) == 1 and r_t.json()[0]["type"] == "bank_detail_change", f"type filter not working: {r_t.json()}"

    # Invoice detail includes exceptions with reasons
    r_inv = client.get(f"/api/v1/invoices/{inv_id}", headers=h)
    assert r_inv.status_code == 200
    assert "exceptions" in r_inv.json(), "Invoice detail must include exceptions list with reasons"
    assert any("impersonation" in (e.get("reason") or "") for e in r_inv.json()["exceptions"])


def test_no_obsolete_extraction_provider_module_or_stale_imports():
    backend = Path(__file__).resolve().parent.parent
    stale_file = backend / "tests" / "test_extraction_providers.py"
    assert not stale_file.exists(), "Obsolete tests/test_extraction_providers.py still present — point to current module or delete"

    for folder in ("app", "tests"):
        for py in (backend / folder).rglob("*.py"):
            txt = py.read_text(encoding="utf-8")
            stale_mod = "app.services." + "extraction_providers"
            assert stale_mod not in txt, f"Stale import of removed module in {py}"

    # Current modules exist and expose working entry points
    from app.services.invoice_pipeline import run_invoice_extraction
    from app.services.document_blocks import read_digital_pdf_blocks, read_ocr_blocks_rapidocr
    assert callable(run_invoice_extraction) and callable(read_digital_pdf_blocks) and callable(read_ocr_blocks_rapidocr)
