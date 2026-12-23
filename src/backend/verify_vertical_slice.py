"""End-to-end verification of the complete manufacturing vertical slice.

Uses an isolated SQLite DB and upload folder inside src/backend/.verify_tmp (never touches techbit.db),
and cleans them up on completion.
"""
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import io
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database as dbmod
from app.config import settings
from app.main import app
from app.models.base import Base
from app.api.deps import get_db

work_dir = Path(__file__).resolve().parent / ".verify_tmp"
work_dir.mkdir(parents=True, exist_ok=True)
tmp_db = str(work_dir / f"verify_{uuid4().hex[:8]}.db")
test_engine = create_engine("sqlite:///" + tmp_db, connect_args={"check_same_thread": False})
TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
Base.metadata.create_all(bind=test_engine)


def override_get_db():
    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
orig_db_url = settings.database_url
orig_session_local = dbmod.SessionLocal
settings.database_url = f"sqlite:///{tmp_db}"
dbmod.SessionLocal = TestSessionLocal

try:
    client = TestClient(app)

    # 1. Register user
    r = client.post("/api/v1/auth/register", json={
        "email": "test@demo.com", "full_name": "Demo User", "password": "demo123"
    })
    assert r.status_code == 201, r.text

    # 2. Login
    r = client.post("/api/v1/auth/login", json={"email": "test@demo.com", "password": "demo123"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 3. Create company
    r = client.post("/api/v1/orgs/", json={
        "slug": f"demo-co-{uuid4().hex[:6]}", "name": "Demo Company", "currency": "MYR"
    }, headers=headers)
    assert r.status_code == 201, r.text

    # 4. Create supplier
    r = client.post("/api/v1/suppliers/", json={"display_name": "Berjaya Parts Sdn Bhd"}, headers=headers)
    assert r.status_code == 201, r.text
    supplier = r.json()

    # 5. Create PO (RM10,000)
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": supplier["id"],
        "po_number": "PO-DEMO-001",
        "ordered_at": "2026-12-20",
        "total_amount": 10000.00,
        "lines": [{
            "line_no": 1, "description": "Brake pads",
            "qty_ordered": 1000, "uom": "pieces",
            "unit_price": 10.0, "amount": 10000.0,
        }],
    }, headers=headers)
    assert r.status_code == 201, r.text
    po = r.json()

    r = client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    assert r.status_code == 200, r.text

    # 6. GRN (700 received) + quality (600 accepted, 100 rejected)
    r = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"],
        "grn_number": "GRN-DEMO-001",
        "received_at": "2026-12-21T10:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 700, "uom": "pieces"}],
    }, headers=headers)
    assert r.status_code == 201, r.text
    grn = r.json()

    r = client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"],
        "qty_inspected": 700,
        "qty_accepted": 600,
        "qty_rejected": 100,
        "qty_pending": 0,
    }, headers=headers)
    assert r.status_code == 201, r.text

    # Real PDF invoice for RM10,000 (billing 1,000 pcs @ RM10 when only 600 accepted)
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(40, 790, "Berjaya Parts Sdn Bhd")
    c.drawString(40, 770, "Invoice No: INV-DEMO-88214")
    c.drawString(40, 750, "Date: 2026-12-22")
    c.drawString(40, 730, "PO No: PO-DEMO-001")
    c.drawString(40, 700, "Brake pads 1000 pieces 10.00 10000.00")
    c.drawString(40, 670, "Total: RM 10000.00")
    c.save()

    # 7. Upload invoice RM10,000 and match
    r = client.post(
        "/api/v1/documents/upload-and-process",
        files={"file": ("invoice.pdf", buf.getvalue(), "application/pdf")},
        data={
            "invoice_number": "INV-DEMO-88214",
            "total": 10000.0,
            "po_id": str(po["id"]),
            "qty": 1000,
            "unit_price": 10.0,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    result = r.json()

    print("Invoice status:", result["invoice"]["status"])
    print("Match verdict:", result["match"]["verdict"])
    print("Amount at risk:", result["match"]["amount_at_risk"])
    print("Expected total:", result["match"]["expected_total"])
    print("Exceptions created:", result["exceptions_created"])

    assert Decimal(str(result["match"]["amount_at_risk"])) == Decimal("4000.00"), "Expected RM4,000 hold"
    assert Decimal(str(result["match"]["expected_total"])) == Decimal("6000.00"), "Expected RM6,000 supported"
    assert result["invoice"]["status"] != "approved", "Must NOT auto-approve"
    assert result["exceptions_created"] >= 1

    # 8. Dashboard KPIs (money as strings)
    r = client.get("/api/v1/dashboard/kpis", headers=headers)
    assert r.status_code == 200, r.text
    kpis = r.json()
    print("Dashboard total_ap:", kpis["total_ap"])
    assert isinstance(kpis["total_ap"], str) and Decimal(kpis["total_ap"]) > 0

    # 9. Exceptions listed (money strings)
    r = client.get("/api/v1/exceptions", headers=headers)
    exceptions = r.json()
    assert len(exceptions) >= 1
    assert all(isinstance(e["amount_at_risk"], str) for e in exceptions)

    print("\nVERTICAL SLICE VERIFIED SUCCESSFULLY: RM10,000 invoice -> RM6,000 supported, RM4,000 held, exception created, never auto-approved.")
finally:
    settings.database_url = orig_db_url
    dbmod.SessionLocal = orig_session_local
    app.dependency_overrides.pop(get_db, None)
    test_engine.dispose()
    import shutil
    shutil.rmtree(work_dir, ignore_errors=True)
