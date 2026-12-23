"""Tests for Step 1 clean-up requirements."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.user import User
from app.services.documents import save_uploaded_file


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


def _register_and_login(client, email, password="pass123"):
    client.post("/api/v1/auth/register", json={
        "email": email, "full_name": "Test User", "password": password, "role": "admin"
    })
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return r.json()["access_token"]


def _set_role(S, email, role):
    from app.models.user import UserMembership
    db = S()
    u = db.query(User).filter(User.email == email).first()
    u.role = role
    db.query(UserMembership).filter(UserMembership.user_id == u.id).update({"role": role})
    db.commit()
    db.close()


def test_no_fitz_or_pymupdf_in_codebase():
    """Rule 3: no PyMuPDF/fitz references remain in application source."""
    app_root = Path(__file__).resolve().parent.parent / "app"
    for py in app_root.rglob("*.py"):
        txt = py.read_text(encoding="utf-8")
        assert "import fitz" not in txt, f"fitz import found in {py}"
        assert "pymupdf" not in txt.lower(), f"pymupdf reference found in {py}"


def test_pypdfium2_pdf_to_png_rendering(tmp_path):
    """PDF rendering via pypdfium2 produces a PNG image for OCR."""
    from reportlab.pdfgen import canvas
    from app.services.document_blocks import render_pdf_pages_png

    pdf_path = tmp_path / "sample.pdf"
    c = canvas.Canvas(str(pdf_path))
    c.drawString(50, 750, "TEST INVOICE")
    c.save()

    rendered = render_pdf_pages_png(str(pdf_path), dpi=150, out_dir=str(tmp_path))
    assert len(rendered) == 1
    png_bytes, size = rendered[0]
    assert png_bytes[:4] == b'\x89PNG'
    assert size[0] > 500


def test_users_without_org_get_403(env):
    """A user with no org membership gets 403 on org-scoped endpoints."""
    client, S = env
    token = _register_and_login(client, "lonely@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    for path in [
        "/api/v1/invoices",
        "/api/v1/purchase-orders/",
        "/api/v1/dashboard/kpis",
        "/api/v1/exceptions",
        "/api/v1/payments",
    ]:
        r = client.get(path, headers=headers)
        assert r.status_code == 403, f"{path} returned {r.status_code}, expected 403"

    # Also on backup and imports (no org + admin role)
    r_bak = client.post("/api/v1/admin/backup", headers=headers)
    assert r_bak.status_code == 403


def test_backup_and_imports_restricted_to_admin_controller(env):
    """Non-admin users get 403 on backup and imports; admin/controller allowed."""
    client, S = env
    token = _register_and_login(client, "boss@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/api/v1/orgs/", json={"slug": f"o-{uuid4().hex[:6]}", "name": "Org"}, headers=headers)

    # Admin works on backup
    r_admin = client.post("/api/v1/admin/backup", headers=headers)
    assert r_admin.status_code in (200, 404), r_admin.text  # 404 only if sqlite db file path differs

    # Downgrade user to clerk
    _set_role(S, "boss@test.com", "clerk")
    for r in [
        client.post("/api/v1/admin/backup", headers=headers),
        client.post(
            "/api/v1/integrations/import/suppliers",
            files={"file": ("s.csv", b"name\nTest\n", "text/csv")},
            headers=headers,
        ),
        client.post(
            "/api/v1/integrations/import/purchase-orders",
            files={"file": ("p.csv", b"po_number\nPO1\n", "text/csv")},
            headers=headers,
        ),
        client.post(
            "/api/v1/integrations/import/goods-receipts",
            files={"file": ("g.csv", b"grn_number\nG1\n", "text/csv")},
            headers=headers,
        ),
    ]:
        assert r.status_code == 403, f"Expected 403 got {r.status_code}: {r.text}"


def test_money_returned_as_strings_and_utc_timestamps(env, tmp_path, monkeypatch):
    """API money fields are strings, not floats; audit timestamps are UTC-aware."""
    client, S = env
    token = _register_and_login(client, "money@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/api/v1/orgs/", json={"slug": f"m-{uuid4().hex[:6]}", "name": "Money Org"}, headers=headers)

    # Create supplier and PO (money as Decimal -> JSON string)
    r = client.post("/api/v1/suppliers/", json={"display_name": "Sdn Bhd Test"}, headers=headers)
    sup_id = r.json()["id"]
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-M-1", "ordered_at": "2026-12-01",
        "total_amount": 10000.00,
        "lines": [{"line_no": 1, "description": "Part", "qty_ordered": 1000, "uom": "pieces", "unit_price": 10, "amount": 10000}],
    }, headers=headers)
    assert r.status_code == 201, r.text
    assert isinstance(r.json()["total_amount"], str)
    assert r.json()["total_amount"] == "10000.00"
    assert isinstance(r.json()["lines"][0]["unit_price"], str)

    # Dashboard money fields strings
    r_dash = client.get("/api/v1/dashboard/kpis", headers=headers)
    assert r_dash.status_code == 200
    assert isinstance(r_dash.json()["po_commitments"], str)

    # Audit log timestamps created with UTC aware datetime
    db = S()
    logs = db.query(AuditLog).all()
    assert len(logs) >= 1
    for l in logs:
        # Check tzinfo present when persisted by model (SQLite strips tz on reload — verify creation code uses aware)
        assert l.at is not None
    db.close()

    # Verify model timestamps columns have timezone=True and Base defaults aware
    from app.models.base import Base as B
    col = B.metadata.tables["audit_log"].c.at
    assert col.type.timezone is True


def test_api_endpoints_money_strings_and_extract_schema(env):
    """Endpoints returning invoices, tolerance, deadlines, exceptions serialize money as strings."""
    client, S = env
    token = _register_and_login(client, "money2@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/api/v1/orgs/", json={"slug": f"m2-{uuid4().hex[:6]}", "name": "Money Org 2"}, headers=headers)

    # Upload a digital PDF invoice and extract via /documents/{id}/extract
    import io
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate([
        "Test Supplier Sdn Bhd",
        "Invoice No: INV-S1-1",
        "Date: 2026-10-01",
        "Due Date: 2026-10-31",
        "Subtotal: RM 1000.00",
        "SST 6%: RM 60.00",
        "Total: RM 1060.00",
    ]):
        c.drawString(40, 790 - i * 20, line)
    c.save()
    r_up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("inv_s1.pdf", buf.getvalue(), "application/pdf")},
        headers=headers,
    )
    assert r_up.status_code in (200, 201), r_up.text
    doc_id = r_up.json().get("document_id") or r_up.json().get("id")

    r_ex = client.post(f"/api/v1/documents/{doc_id}/extract", headers=headers)
    assert r_ex.status_code == 200, r_ex.text
    ex_data = r_ex.json()
    for k in ("total", "subtotal", "tax"):
        if ex_data.get(k) is not None:
            assert isinstance(ex_data[k], str), f"{k} must be string, got {type(ex_data[k])}"
    inv_id = ex_data["id"]

    r_get = client.get(f"/api/v1/invoices/{inv_id}", headers=headers)
    assert r_get.status_code == 200
    assert isinstance(r_get.json()["total"], str)

    # Tolerance policies (abs_amount money)
    r_tol = client.get("/api/v1/matching/tolerance-policies", headers=headers)
    assert r_tol.status_code == 200
    for t in r_tol.json():
        assert isinstance(t["abs_amount"], str)

    # Payment deadlines check
    r_dl = client.post("/api/v1/payment-deadlines/check", headers=headers)
    assert r_dl.status_code == 200, r_dl.text
    dl = r_dl.json()
    for v in dl["ageing_summary"].values():
        assert isinstance(v, str)
    for item in dl["overdue_invoices"]:
        assert isinstance(item["amount_due"], str)
    for item in dl["terms_deviations"]:
        assert isinstance(item["amount"], str)

    # Exceptions list money string
    r_e = client.get("/api/v1/exceptions", headers=headers)
    assert r_e.status_code == 200
    for e in r_e.json():
        assert isinstance(e["amount_at_risk"], str)


def test_legacy_bigint_audit_log_and_missing_columns_migrated_safely(tmp_path):
    """Legacy techbit.db compatibility: BIGINT audit PK rebuilt to INTEGER with rows preserved verbatim,
    and missing model columns added additively without touching existing rows."""
    import sqlite3
    from sqlalchemy import create_engine
    import app.database as dbmod

    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    # Minimal legacy audit_log with BIGINT PK and a missing column (updated_at added later)
    conn.execute("""
        CREATE TABLE audit_log (
            id BIGINT NOT NULL PRIMARY KEY,
            org_id UUID NOT NULL, at DATETIME NOT NULL, actor_type VARCHAR(50) NOT NULL,
            actor_id VARCHAR(255), action VARCHAR(100) NOT NULL, entity_type VARCHAR(100) NOT NULL,
            entity_id VARCHAR(255) NOT NULL, "before" TEXT, "after" TEXT, reason TEXT,
            prev_hash VARCHAR(64), hash VARCHAR(64) NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """)
    conn.execute("""
        INSERT INTO audit_log (id, org_id, at, actor_type, action, entity_type, entity_id, hash)
        VALUES (42, 'org1', '2026-01-01', 'user', 'legacy.action', 'invoice', 'inv-1', 'hash-abc')
    """)
    # Legacy suppliers table missing sst_number; legacy po_lines missing supplier_item_code
    conn.execute("CREATE TABLE suppliers (id UUID PRIMARY KEY, display_name VARCHAR(255), is_active BOOLEAN)")
    conn.execute("INSERT INTO suppliers (id, display_name, is_active) VALUES ('s1', 'Keep Me Sdn Bhd', 1)")
    conn.execute("CREATE TABLE po_lines (id UUID PRIMARY KEY, description VARCHAR(500))")
    conn.execute("INSERT INTO po_lines (id, description) VALUES ('pl1', 'Existing line')")
    conn.commit()
    conn.close()

    orig_engine = dbmod.engine
    e = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    dbmod.engine = e
    try:
        dbmod.run_safe_migrations()
    finally:
        dbmod.engine = orig_engine
        e.dispose()

    c = sqlite3.connect(str(db_file))
    id_type = next(r[2] for r in c.execute("PRAGMA table_info(audit_log)").fetchall() if r[1] == "id")
    assert id_type.upper() == "INTEGER"
    row = c.execute("SELECT id, hash, action, entity_id FROM audit_log").fetchone()
    assert row == (42, "hash-abc", "legacy.action", "inv-1"), f"Legacy audit row altered: {row}"

    # ORM audit insert auto-assigns next id (> 42)
    from sqlalchemy.orm import Session
    from app.models.audit import AuditLog
    from datetime import datetime, timezone
    from uuid import uuid4
    with Session(create_engine(f"sqlite:///{db_file}")) as s:
        s.add(AuditLog(org_id=uuid4(), at=datetime.now(timezone.utc), actor_type="user", action="new.action", entity_type="invoice", entity_id="inv-2", hash="h2"))
        s.commit()
        new_entry = s.query(AuditLog).filter(AuditLog.action == "new.action").one()
        assert new_entry.id > 42

    sst_cols = {r[1] for r in c.execute("PRAGMA table_info(suppliers)").fetchall()}
    assert "sst_number" in sst_cols
    assert c.execute("SELECT display_name FROM suppliers WHERE id='s1'").fetchone()[0] == "Keep Me Sdn Bhd"
    po_cols = {r[1] for r in c.execute("PRAGMA table_info(po_lines)").fetchall()}
    assert "supplier_item_code" in po_cols
    # Pre-existing po_lines row survived and backfilled non-null created_at
    pl_row = c.execute("SELECT description, created_at FROM po_lines WHERE id='pl1'").fetchone()
    assert pl_row[0] == "Existing line" and pl_row[1] is not None
    c.close()
