"""Tests for Step 3 smooth daily workflow: batch upload, process->approve->pay, GRN import."""
import time
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.models.user import User, UserMembership
from app.services.documents import save_uploaded_file


@pytest.fixture
def env(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)

    # Point settings.database_url to tmp file so background jobs' SessionLocal works on same DB
    db_file = tmp_path / "batch_test.db"
    file_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=file_engine)
    FileSession = sessionmaker(autocommit=False, autoflush=False, bind=file_engine)

    import app.database as dbmod
    monkeypatch.setattr(dbmod, "SessionLocal", FileSession)

    from app.config import settings
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_file}")

    def override_get_db():
        db = FileSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    yield client, FileSession, tmp_path
    app.dependency_overrides.pop(get_db, None)


def _admin_setup(client, S):
    email = f"admin-{uuid4().hex[:6]}@test.com"
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Admin", "password": "pass123"})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "pass123"})
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"org-{uuid4().hex[:8]}", "name": "Manufacturer Sdn Bhd"}, headers=headers)
    org_id = r.json()["id"]
    return headers, org_id, email


def test_invoice_process_approve_pay_flow(env, monkeypatch):
    """Flow: create invoice -> process -> exception or awaiting_approval -> human approve -> payment."""
    client, S, tmp_path = env
    headers, org_id, _ = _admin_setup(client, S)

    # Create supplier, PO (issued), GRN with quality
    r = client.post("/api/v1/suppliers/", json={"display_name": "Supplier Sdn Bhd"}, headers=headers)
    sup_id = r.json()["id"]
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-FLOW-1", "ordered_at": "2026-12-01",
        "total_amount": 10000, "lines": [{"line_no": 1, "description": "Brake pads", "qty_ordered": 1000, "uom": "pieces", "unit_price": 10, "amount": 10000}],
    }, headers=headers)
    po = r.json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)

    r = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-FLOW-1", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 700, "uom": "pieces"}],
    }, headers=headers)
    grn = r.json()
    r = client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 700, "qty_accepted": 600, "qty_rejected": 100, "qty_pending": 0,
    }, headers=headers)
    assert r.status_code == 201, r.text

    # Create clean invoice (600 x RM10 = RM6,000 within accepted qty) via DB+service
    db = S()
    from app.models.invoice import Document, InvoiceLine
    doc = Document(org_id=__import__("uuid").UUID(org_id), channel="upload", storage_path=str(tmp_path / "a.pdf"),
                   sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now())
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 dummy")
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=__import__("uuid").UUID(org_id), document_id=doc.id, supplier_id=__import__("uuid").UUID(sup_id),
        po_id=__import__("uuid").UUID(po["id"]), invoice_number="INV-CLEAN-1", invoice_number_norm="INVCLEAN1",
        invoice_date=date.today(), currency="MYR", subtotal=Decimal("6000"), tax=Decimal("0"),
        total=Decimal("6000"), status="received",
    )
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="Brake pads", qty=Decimal("600"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("6000"), po_line_id=__import__("uuid").UUID(po["lines"][0]["id"])))
    db.commit()
    inv_id = str(inv.id)
    db.close()

    # Cannot pay before approval
    r = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=6000", json={}, headers=headers)
    assert r.status_code == 400

    # 1 click process -> should go to awaiting_approval
    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "awaiting_approval", r.json()

    # 1 click approve -> approved
    r = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"

    # Now payment allowed
    r = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=6000", json={}, headers=headers)
    assert r.status_code == 201, r.text


def test_viewer_and_clerk_cannot_approve_via_endpoint(env):
    """Viewer/clerk roles cannot approve invoices via HTTP."""
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    # Create invoice via upload-and-process clean (or DB)
    r = client.post("/api/v1/suppliers/", json={"display_name": "Sup"}, headers=headers)
    sup_id = r.json()["id"]
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-PERM-1", "ordered_at": "2026-12-01",
        "total_amount": 1000, "lines": [{"line_no": 1, "description": "P", "qty_ordered": 100, "uom": "pieces", "unit_price": 10, "amount": 1000}],
    }, headers=headers)
    po = r.json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    # GRN full 100 accepted
    r = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-PERM-1", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 100, "uom": "pieces"}],
    }, headers=headers)
    grn = r.json()
    client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 100, "qty_accepted": 100, "qty_rejected": 0, "qty_pending": 0,
    }, headers=headers)

    # Create invoice via manual entry
    db = S()
    from app.models.invoice import Document, InvoiceLine
    doc = Document(org_id=__import__("uuid").UUID(org_id), channel="upload", storage_path="/tmp/p.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now())
    db.add(doc)
    db.flush()
    inv = Invoice(org_id=__import__("uuid").UUID(org_id), document_id=doc.id, supplier_id=__import__("uuid").UUID(sup_id), po_id=__import__("uuid").UUID(po["id"]), invoice_number="INV-PERM-1", invoice_number_norm="INVP1", invoice_date=date.today(), currency="MYR", total=Decimal("1000"), status="awaiting_approval")
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="P", qty=Decimal("100"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("1000"), po_line_id=__import__("uuid").UUID(po["lines"][0]["id"])))
    db.commit()
    inv_id = str(inv.id)
    db.close()

    # Register a viewer user, add membership as clerk in this org
    client.post("/api/v1/auth/register", json={"email": "clerk@test.com", "full_name": "Clerk", "password": "pass123"})
    db = S()
    cl = db.query(User).filter(User.email == "clerk@test.com").first()
    cl.role = "clerk"
    db.add(UserMembership(user_id=cl.id, org_id=__import__("uuid").UUID(org_id), role="clerk"))
    db.commit()
    db.close()

    r = client.post("/api/v1/auth/login", json={"email": "clerk@test.com", "password": "pass123"})
    c_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    r_app = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=c_headers)
    assert r_app.status_code == 403


def test_batch_upload_jobs_and_grn_import(env):
    """Batch upload returns job id and status is queryable; GRN CSV import creates GRNs."""
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)

    # Upload 3 PDF files in a batch (real PDFs generated by reportlab so extraction runs)
    from reportlab.pdfgen import canvas
    import io
    files = []
    for i in range(3):
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        for y, line in [(780, "Test Supplier Sdn Bhd"), (755, f"Invoice No: INV-BATCH-{i}"), (735, "Date: 2026-12-01"),
                        (715, "PO No: PO-BATCH-1"), (675, "Description Qty UOM Unit Price Amount"),
                        (655, f"Item {i} 10 pieces 10.00 100.00"), (620, "Total: RM 100.00")]:
            c.drawString(50, y, line)
        c.save()
        files.append(("files", (f"batch_{i}.pdf", buf.getvalue(), "application/pdf")))

    r = client.post("/api/v1/documents/batch-upload", files=files, headers=headers)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert r.json()["queued"] == 3

    # Poll job status (TestClient runs background tasks on response completion)
    r2 = client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers)
    assert r2.status_code == 200, r2.text
    data = r2.json()
    assert data["total_files"] == 3
    assert data["status"] in ("queued", "running", "completed")

    # GRN import via CSV
    r_sup = client.post("/api/v1/suppliers/", json={"display_name": "Import Sup"}, headers=headers)
    r_po = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": r_sup.json()["id"], "po_number": "PO-GRN-IMP-1", "ordered_at": "2026-12-01",
        "total_amount": 5000, "lines": [{"line_no": 1, "description": "Part", "qty_ordered": 500, "uom": "pieces", "unit_price": 10, "amount": 5000}],
    }, headers=headers)
    assert r_po.status_code == 201, r_po.text

    grn_csv = b"grn_number,po_number,received_at,qty_received,qty_accepted,qty_rejected\nGRN-IMP-1,PO-GRN-IMP-1,2026-12-05,100,90,10\n"
    r_imp = client.post(
        "/api/v1/integrations/import/goods-receipts",
        files={"file": ("grns.csv", grn_csv, "text/csv")},
        headers=headers,
    )
    assert r_imp.status_code == 200, r_imp.text
    assert r_imp.json()["grns_created"] == 1


def test_process_blocks_on_pending_review_fields_then_proceeds_after_review(env):
    """Low-confidence pending_review fields block /process until confirmed; bbox evidence returned."""
    from reportlab.pdfgen import canvas
    import io

    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)

    # Create PO so matching can succeed once reviewed
    r = client.post("/api/v1/suppliers/", json={"display_name": "Test Supplier Sdn Bhd"}, headers=headers)
    sup_id = r.json()["id"]
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-REV-1", "ordered_at": "2026-12-01",
        "total_amount": 100, "lines": [{"line_no": 1, "description": "Item A", "qty_ordered": 10, "uom": "pieces", "unit_price": 10, "amount": 100}],
    }, headers=headers)
    po = r.json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    r = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-REV-1", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 10, "uom": "pieces"}],
    }, headers=headers)
    grn = r.json()
    client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 10, "qty_accepted": 10, "qty_rejected": 0, "qty_pending": 0,
    }, headers=headers)

    # Digital PDF without PO number and with ambiguous/missing date -> missing fields have lower confidence
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(40, 780, "Test Supplier Sdn Bhd")
    c.drawString(40, 760, "Invoice No: INV-REV-GATE-1")
    c.drawString(40, 745, "Date: 2026-12-03")
    c.drawString(40, 730, "PO No: PO-REV-1")
    c.drawString(40, 700, "Item A 10 pieces 10.00 100.00")
    c.drawString(40, 670, "Subtotal: RM 100.00")
    c.drawString(40, 655, "Total: RM 100.00")
    c.save()

    # Insert low-confidence InvoiceField directly to deterministically exercise review gate
    r_up = client.post("/api/v1/documents/upload", files={"file": ("rev.pdf", buf.getvalue(), "application/pdf")}, headers=headers)
    doc_id = r_up.json()["id"]

    from app.services.documents import create_invoice_from_document
    from app.models.invoice import InvoiceField
    db = S()
    inv = create_invoice_from_document(
        db=db, org_id=__import__("uuid").UUID(org_id), document_id=__import__("uuid").UUID(doc_id),
        manual_overrides={"po_number": "PO-REV-1", "supplier_name": "Test Supplier Sdn Bhd"},
        use_llm_fallback=False,
    )
    # Force a pending_review field (simulating low OCR confidence)
    db.add(InvoiceField(
        invoice_id=inv.id, field="myinvois_uid", value="", confidence=Decimal("0.400"),
        version=2, source="ocr", validation_status="pending_review",
        bbox='{"page": 1, "norm_bbox": [0.1, 0.1, 0.3, 0.12], "text": ""}',
    ))
    inv.status = "extraction_review"
    db.commit()
    inv_id = str(inv.id)
    db.close()

    # /process must NOT match while pending_review fields exist
    r_p = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r_p.status_code == 200
    assert r_p.json()["status"] == "extraction_review"

    # GET detail includes bbox for highlight overlay
    r_det = client.get(f"/api/v1/invoices/{inv_id}", headers=headers)
    flds = r_det.json()["fields"]
    assert any(f.get("bbox") for f in flds)

    # Confirm field via review PUT -> status becomes received, then /process can run
    r_c = client.put(f"/api/v1/invoices/{inv_id}/fields/myinvois_uid?value=", json={}, headers=headers)
    assert r_c.status_code == 200, r_c.text
    r_p2 = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r_p2.status_code == 200
    assert r_p2.json()["status"] in ("awaiting_approval", "exception")


def test_multiple_open_exceptions_not_bypassed_by_single_approve_and_rematch_dedup(env):
    """Approving one of two open exceptions keeps invoice in exception & blocks payment; re-match does not duplicate."""
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)

    r_sup = client.post("/api/v1/suppliers/", json={"display_name": "Multi Sup"}, headers=headers)
    r_po = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": r_sup.json()["id"], "po_number": "PO-MULTI-1", "ordered_at": "2026-12-01",
        "total_amount": 2000, "lines": [
            {"line_no": 1, "description": "P1", "qty_ordered": 100, "uom": "pieces", "unit_price": 10, "amount": 1000},
            {"line_no": 2, "description": "P2", "qty_ordered": 100, "uom": "pieces", "unit_price": 10, "amount": 1000},
        ],
    }, headers=headers)
    po = r_po.json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    # GRN line 1 only 50 received & accepted, line 2 full 100; PO price 10
    r_g = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-MULTI-1", "received_at": "2026-12-02T08:00:00",
        "lines": [
            {"po_line_id": po["lines"][0]["id"], "qty_received": 50, "uom": "pieces"},
            {"po_line_id": po["lines"][1]["id"], "qty_received": 100, "uom": "pieces"},
        ],
    }, headers=headers)
    grn = r_g.json()
    for gl, acc in zip(grn["lines"], (50, 100)):
        client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
            "grn_line_id": gl["id"], "qty_inspected": acc, "qty_accepted": acc, "qty_rejected": 0, "qty_pending": 0,
        }, headers=headers)

    # Line 1 qty over-receipt (100 vs 50 accepted @ RM10); Line 2 price variance (RM12 vs RM10)
    db = S()
    from app.models.invoice import Document, InvoiceLine
    from uuid import UUID
    doc = Document(org_id=UUID(org_id), channel="upload", storage_path="/tmp/m.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime.now())
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=UUID(org_id), document_id=doc.id, supplier_id=UUID(r_sup.json()["id"]), po_id=UUID(po["id"]),
        invoice_number="INV-MULTI-1", invoice_number_norm="INVMULTI1", invoice_date=date.today(),
        currency="MYR", subtotal=Decimal("2200"), tax=Decimal("0"), total=Decimal("2200"), status="received",
    )
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="P1", qty=Decimal("100"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("1000"), po_line_id=UUID(po["lines"][0]["id"])))
    db.add(InvoiceLine(invoice_id=inv.id, line_no=2, description="P2", qty=Decimal("100"), uom="pieces", unit_price=Decimal("12"), amount=Decimal("1200"), po_line_id=UUID(po["lines"][1]["id"])))
    db.commit()
    inv_id = str(inv.id)
    db.close()

    r1 = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r1.json()["status"] == "exception"
    excs = client.get(f"/api/v1/exceptions?status=open", headers=headers).json()
    inv_excs = [e for e in excs if e["invoice_id"] == inv_id]
    assert len(inv_excs) >= 2, f"Expected >=2 exceptions (price+qty), got {len(inv_excs)}"

    # Re-running /process must NOT duplicate open exceptions
    client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    excs2 = client.get(f"/api/v1/exceptions?status=open", headers=headers).json()
    inv_excs2 = [e for e in excs2 if e["invoice_id"] == inv_id]
    assert len(inv_excs2) == len(inv_excs), "Re-matching duplicated open exceptions"

    # Approve just the first exception via exception action endpoint -> invoice must NOT be fully approved
    first_eid = inv_excs2[0]["id"]
    r_a1 = client.post(f"/api/v1/exceptions/{first_eid}/actions?action=approve", json={}, headers=headers)
    assert r_a1.status_code == 200, r_a1.text
    r_inv = client.get(f"/api/v1/invoices/{inv_id}", headers=headers)
    assert r_inv.json()["status"] == "exception"

    # Payment must still be blocked
    r_pay_block = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=100", json={}, headers=headers)
    assert r_pay_block.status_code == 400

    # Resolve remaining open exceptions -> invoice approved -> payment allowed
    remaining = client.get(f"/api/v1/exceptions?status=open", headers=headers).json()
    for e in [e for e in remaining if e["invoice_id"] == inv_id]:
        ra = client.post(f"/api/v1/exceptions/{e['id']}/actions?action=approve", json={}, headers=headers)
        assert ra.status_code == 200, ra.text

    r_inv2 = client.get(f"/api/v1/invoices/{inv_id}", headers=headers)
    assert r_inv2.json()["status"] == "approved"
    r_pay = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=2200", json={}, headers=headers)
    assert r_pay.status_code == 201, r_pay.text


def test_upload_and_process_does_not_duplicate_extracted_lines(env):
    """upload-and-process replaces auto-extracted lines with explicit line; money consistent."""
    from reportlab.pdfgen import canvas
    import io

    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    r = client.post("/api/v1/suppliers/", json={"display_name": "Berjaya Parts Sdn Bhd"}, headers=headers)
    sup_id = r.json()["id"]
    r = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-UP-1", "ordered_at": "2026-12-01",
        "total_amount": 10000, "lines": [{"line_no": 1, "description": "Brake pads", "qty_ordered": 1000, "uom": "pieces", "unit_price": 10, "amount": 10000}],
    }, headers=headers)
    po = r.json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    r = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-UP-1", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 700, "uom": "pieces"}],
    }, headers=headers)
    grn = r.json()
    client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 700, "qty_accepted": 600, "qty_rejected": 100, "qty_pending": 0,
    }, headers=headers)

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(40, 790, "Berjaya Parts Sdn Bhd")
    c.drawString(40, 770, "Invoice No: INV-UP-1")
    c.drawString(40, 730, "PO No: PO-UP-1")
    c.drawString(40, 700, "Brake pads 1000 pieces 10.00 10000.00")
    c.drawString(40, 670, "Total: RM 10000.00")
    c.save()

    r_up = client.post(
        "/api/v1/documents/upload-and-process",
        files={"file": ("up.pdf", buf.getvalue(), "application/pdf")},
        data={"invoice_number": "INV-UP-1", "total": 10000.0, "po_id": po["id"], "qty": 1000, "unit_price": 10.0},
        headers=headers,
    )
    assert r_up.status_code == 201, r_up.text
    body = r_up.json()
    assert body["invoice"]["status"] == "exception"
    assert Decimal(str(body["match"]["amount_at_risk"])) == Decimal("4000.00")
    assert Decimal(str(body["match"]["expected_total"])) == Decimal("6000.00")

    det = client.get(f"/api/v1/invoices/{body['invoice']['id']}", headers=headers).json()
    assert len(det["lines"]) == 1, f"Expected exactly 1 invoice line, got {len(det['lines'])}"
    assert Decimal(str(det["lines"][0]["amount"])) == Decimal("10000.00")
    assert Decimal(str(det["subtotal"])) == Decimal(str(det["total"]))


def test_upload_and_process_clean_match_stays_blocked_by_open_control_exception(env):
    """A clean 3-way match must not report awaiting_approval while a control exception is open
    (here: the printed supplier is not in supplier master, so upload opens unknown_supplier)."""
    from reportlab.pdfgen import canvas
    import io

    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    sup_id = client.post("/api/v1/suppliers/", json={"display_name": "Berjaya Parts Sdn Bhd"}, headers=headers).json()["id"]
    po = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-UP-2", "ordered_at": "2026-12-01",
        "total_amount": 1000, "lines": [{"line_no": 1, "description": "Brake pads", "qty_ordered": 100, "uom": "pieces", "unit_price": 10, "amount": 1000}],
    }, headers=headers).json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    grn = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-UP-2", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 100, "uom": "pieces"}],
    }, headers=headers).json()
    client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 100, "qty_accepted": 100, "qty_rejected": 0, "qty_pending": 0,
    }, headers=headers)

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(40, 790, "Zenith Unknown Trading Sdn Bhd")
    c.drawString(40, 770, "Invoice No: INV-UP-2")
    c.drawString(40, 730, "PO No: PO-UP-2")
    c.drawString(40, 700, "Brake pads 100 pieces 10.00 1000.00")
    c.drawString(40, 670, "Total: RM 1000.00")
    c.save()
    r_up = client.post(
        "/api/v1/documents/upload-and-process",
        files={"file": ("up2.pdf", buf.getvalue(), "application/pdf")},
        data={"invoice_number": "INV-UP-2", "total": 1000.0, "po_id": po["id"], "qty": 100, "unit_price": 10.0},
        headers=headers,
    )
    assert r_up.status_code == 201, r_up.text
    body = r_up.json()
    det = client.get(f"/api/v1/invoices/{body['invoice']['id']}", headers=headers).json()
    open_types = {e["type"] for e in det.get("exceptions", []) if e["status"] not in ("resolved", "rejected")}
    assert open_types, "fixture should open a control exception"
    assert body["match"]["verdict"] == "clean", body["match"]
    assert body["invoice"]["status"] != "awaiting_approval", (body["invoice"]["status"], open_types)
