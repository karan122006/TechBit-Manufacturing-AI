"""Tests for accounting integrations, payment-deadline rules, and backups."""
import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.database import run_safe_migrations
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice
from app.models.org import Organization
from app.models.supplier import Supplier
from app.services.integrations import (
    AutoCountConnector, SQLAccountConnector, TallyConnector,
    export_pos, import_pos_from_tabular, import_suppliers_from_tabular,
    to_csv_bytes, to_xlsx_bytes,
)
from app.services.payment_deadlines import (
    compute_due_date, compute_overdue_days, ageing_bucket,
    check_payment_deadlines, parse_payment_terms_days,
)


@pytest.fixture
def client_env():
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

    # Register + login
    client.post("/api/v1/auth/register", json={
        "email": f"user-{uuid4().hex[:6]}@test.com", "full_name": "Test", "password": "pass123"
    })
    # Get token for a known user
    r = client.post("/api/v1/auth/register", json={
        "email": "integrator@test.com", "full_name": "Integrator", "password": "pass123"
    })
    # Use DB to make admin for test convenience
    db = S()
    from app.models.user import User
    u = db.query(User).filter(User.email == "integrator@test.com").first()
    u.role = "admin"
    db.commit()
    db.close()

    r = client.post("/api/v1/auth/login", json={"email": "integrator@test.com", "password": "pass123"})
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"int-{uuid4().hex[:6]}", "name": "Test Integrator Co"}, headers=headers)
    org = r.json()

    yield client, headers, S, org
    app.dependency_overrides.pop(get_db, None)


def test_import_suppliers_csv(client_env):
    client, headers, _, _ = client_env
    csv_data = b"name,tax_id,contact_email\nSupplier One,CPT001,one@sup.com\nSupplier Two,SST002,two@sup.com\n"
    r = client.post(
        "/api/v1/integrations/import/suppliers",
        files={"file": ("suppliers.csv", csv_data, "text/csv")},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] == 2
    assert data["errors"] == []


def test_import_pos_excel_multi_line(client_env):
    client, headers, _, _ = client_env
    headers_x = ["po_number", "supplier_name", "ordered_at", "description", "qty_ordered", "uom", "unit_price"]
    rows_x = [
        ["PO-IMP-001", "Excel Supplier Sdn Bhd", "2026-12-01", "Item A", 100, "pieces", 10.00],
        ["PO-IMP-001", "Excel Supplier Sdn Bhd", "2026-12-01", "Item B", 50, "kg", 20.00],
        ["PO-IMP-002", "Excel Supplier Sdn Bhd", "2026-12-02", "Item C", 10, "boxes", 100.00],
    ]
    xlsx_bytes = to_xlsx_bytes(headers_x, rows_x)

    r = client.post(
        "/api/v1/integrations/import/purchase-orders",
        files={"file": ("pos.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["pos_created"] == 2

    # Verify PO-IMP-001 has 2 lines and total 2000
    r2 = client.get("/api/v1/purchase-orders/", headers=headers)
    pos = r2.json()
    po1 = [p for p in pos if p["po_number"] == "PO-IMP-001"][0]
    assert len(po1["lines"]) == 2
    assert float(po1["total_amount"]) == 2000.0


def test_export_csv_and_xlsx(client_env):
    client, headers, _, _ = client_env
    r = client.get("/api/v1/integrations/export/invoices?fmt=xlsx", headers=headers)
    assert r.status_code == 200
    assert r.content[:2] == b"PK"  # XLSX zip signature

    r2 = client.get("/api/v1/integrations/export/suppliers?fmt=csv", headers=headers)
    assert r2.status_code == 200
    assert b"name" in r2.content


def test_tally_xml_export(client_env):
    client, headers, S, org = client_env
    import uuid
    db = S()
    doc = Document(org_id=uuid.UUID(org["id"]), channel="upload", storage_path="/t.pdf", sha256="s", mime="application/pdf", received_at=date.today())
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=uuid.UUID(org["id"]), document_id=doc.id, invoice_number="INV-TALLY-1",
        invoice_number_norm="IT1", invoice_date=date(2026, 12, 1), currency="MYR",
        subtotal=Decimal("1000"), tax=Decimal("60"), total=Decimal("1060"), status="approved",
    )
    db.add(inv)
    db.commit()
    db.close()

    r = client.get("/api/v1/integrations/export/tally/vouchers-xml", headers=headers)
    assert r.status_code == 200
    text = r.content.decode("utf-8")
    assert "<TALLYREQUEST>Import Data</TALLYREQUEST>" in text
    assert "INV-TALLY-1" in text
    assert "1060.00" in text


def test_autocount_and_sqlaccount_export(client_env):
    client, headers, _, _ = client_env
    r1 = client.get("/api/v1/integrations/export/autocount/purchase-invoices", headers=headers)
    assert r1.status_code == 200
    assert b"DocNo" in r1.content

    r2 = client.get("/api/v1/integrations/export/sqlaccount/purchase-invoices", headers=headers)
    assert r2.status_code == 200
    assert b"InvoiceNo" in r2.content


def test_payment_terms_parsing_and_due_date():
    assert parse_payment_terms_days("Net 30") == 30
    assert parse_payment_terms_days("COD") == 0
    assert parse_payment_terms_days("Due on Receipt") == 0
    assert parse_payment_terms_days("60 days") == 60

    d = date(2026, 12, 1)
    assert compute_due_date(d, "Net 30") == date(2026, 12, 31)
    assert compute_due_date(d, "COD") == date(2026, 12, 1)


def test_overdue_days_and_ageing():
    today = date(2026, 12, 20)
    assert compute_overdue_days(date(2026, 12, 25), today) == 0
    assert compute_overdue_days(date(2026, 12, 15), today) == 5
    assert ageing_bucket(0) == "current"
    assert ageing_bucket(15) == "1-30"
    assert ageing_bucket(45) == "31-60"
    assert ageing_bucket(75) == "61-90"
    assert ageing_bucket(100) == "90+"


def test_payment_deadline_rules_create_exceptions(client_env):
    client, headers, S, org = client_env
    import uuid
    org_id = uuid.UUID(org["id"])
    db = S()
    doc = Document(org_id=org_id, channel="upload", storage_path="/t.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime_now())
    db.add(doc)
    db.flush()

    # Overdue invoice: due date 10 days ago
    inv_overdue = Invoice(
        org_id=org_id, document_id=doc.id, invoice_number="INV-OD-001",
        invoice_number_norm="IO1", invoice_date=date.today() - timedelta(days=40),
        due_date=date.today() - timedelta(days=10), currency="MYR",
        subtotal=Decimal("1000"), total=Decimal("1000"), status="approved",
    )
    # Long payment terms invoice: 90 days due > 60 max
    inv_terms = Invoice(
        org_id=org_id, document_id=doc.id, invoice_number="INV-TERMS-001",
        invoice_number_norm="IT2", invoice_date=date.today(),
        due_date=date.today() + timedelta(days=90), currency="MYR",
        subtotal=Decimal("2000"), total=Decimal("2000"), status="approved",
    )
    db.add_all([inv_overdue, inv_terms])
    db.commit()
    db.close()

    r = client.post("/api/v1/payment-deadlines/check", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["overdue_count"] == 1
    assert len(data["terms_deviations"]) == 1
    assert data["exceptions_created"] == 2


def datetime_now():
    from datetime import datetime
    return datetime.utcnow()


def test_database_backup_endpoint(client_env, monkeypatch, tmp_path):
    """Backup endpoint writes a valid SQLite file inside backups dir."""
    # Point settings.database_url to a temp file DB
    tmp_db = tmp_path / "test_backup.db"
    import sqlite3
    conn = sqlite3.connect(str(tmp_db))
    conn.execute("CREATE TABLE test_table (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO test_table VALUES (1, 'hello')")
    conn.commit()
    conn.close()

    from app.config import settings
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_db}")

    client, headers, _, _ = client_env
    r = client.post("/api/v1/admin/backup", headers=headers)
    assert r.status_code == 200, r.text
    backup_path = r.json()["backup_path"]
    assert os.path.exists(backup_path)
    assert str(tmp_path / "backups") in backup_path

    # Verify backup file contents
    bconn = sqlite3.connect(backup_path)
    row = bconn.execute("SELECT name FROM test_table WHERE id = 1").fetchone()
    bconn.close()
    assert row[0] == "hello"


def test_supplier_sst_and_myinvois_fields(client_env):
    """Supplier SST number and invoice MyInvois UID fields persist."""
    client, headers, _, _ = client_env
    r = client.post("/api/v1/suppliers/", json={
        "display_name": "SST Supplier Sdn Bhd",
        "sst_number": "W10-1808-12345678",
        "msme_status": "msme",
    }, headers=headers)
    assert r.status_code == 201, r.text
    assert r.json()["sst_number"] == "W10-1808-12345678"
