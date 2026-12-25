"""Duplicate check must only flag later-received invoices against non-rejected earlier ones,
never set duplicate_of on the earliest invoice, and allow original to be approved and paid."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database as dbmod
from app.api.deps import get_db
from app.demo_data import build_demo_pdf_bytes, build_scanned_pdf_bytes
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Invoice
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services import documents as docs_svc
from app.services.documents import apply_record_control_checks
from app.services.matching import check_duplicate_invoice


@pytest.fixture
def env(tmp_path, monkeypatch):
    def _fake_uploads(org_id):
        d = tmp_path / "uploads" / str(org_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(docs_svc, "get_uploads_dir", _fake_uploads)

    db_file = tmp_path / "dup.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    S = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    orig_session_local = dbmod.SessionLocal
    monkeypatch.setattr(dbmod, "SessionLocal", S)

    def override_get_db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    client.post("/api/v1/auth/register", json={"email": "admin@dupfix.com", "full_name": "Admin Dup", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@dupfix.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"dupfix-{uuid4().hex[:8]}", "name": "Dup Fix Mfg"}, headers=headers)
    org_id = UUID(r.json()["id"])

    # Ensure org selection header/context resolves to our new org
    from app.models.user import User
    from app.models.user import UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@dupfix.com").first()
    u.role = "admin"
    # Remove any auto-created registration org membership so current_org_id is unambiguously our org
    db.query(UserMembership).filter(UserMembership.user_id == u.id, UserMembership.org_id != org_id).delete(synchronize_session=False)
    if not db.query(UserMembership).filter(UserMembership.user_id == u.id, UserMembership.org_id == org_id).first():
        db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))

    sup = Supplier(org_id=org_id, display_name="Sinar Elektronik Sdn Bhd", sst_number="W10-1808-10000002", is_active=True)
    db.add(sup)
    db.flush()

    po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-202610-0003", status="issued", ordered_at=date(2026, 10, 1), delivery_date=date(2026, 10, 15), payment_terms="Net 30", currency="MYR", total_amount=Decimal("150000.00"))
    db.add(po)
    db.flush()

    line_defs = [
        ("Ball Bearing 6204-2RS", "BRG-6204", "2000.000", "pieces", "14.7500", "29500.00", "1200.000"),
        ("Silicone Sealant Grey", "SIL-GRY", "1500.000", "litres", "32.0000", "48000.00", "800.000"),
        ("Brake Pad Set Front", "BP-F201", "2000.000", "pieces", "28.5000", "57000.00", "1200.000"),
    ]
    grn = GoodsReceipt(org_id=org_id, po_id=po.id, grn_number="GRN-202610-0003", received_at=datetime(2026, 10, 5, 10, 30))
    db.add(grn)
    db.flush()
    for ln_no, (desc, sku, qty_o, uom, price, amt, recv_q) in enumerate(line_defs, start=1):
        pl = PurchaseOrderLine(po_id=po.id, line_no=ln_no, description=desc, sku=sku, qty_ordered=Decimal(qty_o), uom=uom, unit_price=Decimal(price), amount=Decimal(amt), qty_received_cumulative=Decimal(recv_q), qty_accepted_cumulative=Decimal(recv_q))
        db.add(pl)
        db.flush()
        gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal(recv_q), uom=uom)
        db.add(gl)
        db.flush()
        db.add(QualityInspection(grn_line_id=gl.id, qty_inspected=Decimal(recv_q), qty_accepted=Decimal(recv_q), qty_rejected=Decimal("0"), qty_pending=Decimal("0"), inspection_date=date(2026, 10, 5)))
    db.commit()

    # Invoice PDF content matching SCAN-202612-002 (digital text layer + image-only scanned copy)
    spec_lines = [
        ("Ball Bearing 6204-2RS", "1200.000", "pieces", "14.7500", "17700.00"),
        ("Silicone Sealant Grey", "800.000", "litres", "32.0000", "25600.00"),
        ("Brake Pad Set Front", "1200.000", "pieces", "28.5000", "34200.00"),
    ]
    inv_date = (date.today()).isoformat()
    due_date = (date.today() + timedelta(days=30)).isoformat()
    dig_pdf = build_demo_pdf_bytes(
        "Sinar Elektronik Sdn Bhd", "SCAN-202612-002", "PO-202610-0003", inv_date, spec_lines,
        "77,500.00", "7,750.00", "85,250.00", tax_rate=Decimal("0.10"), sst_number="W10-1808-10000002",
    )
    scanned_pdf = build_scanned_pdf_bytes(dig_pdf)

    yield {"client": client, "S": S, "org_id": org_id, "sup_id": sup.id, "headers": headers, "dig_pdf": dig_pdf, "scanned_pdf": scanned_pdf}

    app.dependency_overrides.pop(get_db, None)
    db.close()
    engine.dispose()


def _upload_one(client, headers, filename: str, content: bytes) -> dict:
    r_up = client.post(
        "/api/v1/documents/batch-upload",
        files=[("files", (filename, content, "application/pdf"))],
        headers=headers,
    )
    assert r_up.status_code == 202, r_up.text
    job_id = r_up.json()["job_id"]
    r_job = client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers)
    assert r_job.status_code == 200
    job = r_job.json()
    assert job["status"] == "completed", f"Batch job did not complete: {job}"
    item = job["items"][0]
    assert item["status"] == "done" and item.get("invoice_id"), f"Upload failed to create invoice: {item}"
    return item


def test_upload_duplicate_reject_then_approve_and_pay_original(env):
    client, headers, S = env["client"], env["headers"], env["S"]

    # 1. Upload SCAN-202612-002.pdf (original)
    item1 = _upload_one(client, headers, "SCAN-202612-002.pdf", env["dig_pdf"])
    orig_id = item1["invoice_id"]
    r1 = client.get(f"/api/v1/invoices/{orig_id}", headers=headers).json()
    assert r1["invoice_number"] == "SCAN-202612-002"
    assert r1["status"] == "awaiting_approval", f"Original should start clean awaiting_approval, got {r1['status']} exs={r1['exceptions']}"
    orig_total = r1["total"]

    # 2. Upload SCAN-202612-002_scanned.pdf (duplicate)
    item2 = _upload_one(client, headers, "SCAN-202612-002_scanned.pdf", env["scanned_pdf"])
    dup_id = item2["invoice_id"]
    assert dup_id != orig_id, "Distinct files must produce distinct invoice rows"
    d1 = client.get(f"/api/v1/invoices/{dup_id}", headers=headers).json()
    assert d1["status"] == "exception", f"Second upload must be exception, got {d1}"
    dup_exs_open = [e for e in d1["exceptions"] if e["status"] not in ("resolved", "rejected")]
    assert any(e["type"] == "duplicate_invoice" for e in dup_exs_open), f"Duplicate missing duplicate_invoice exception: {d1['exceptions']}"

    # Original still untouched, not marked duplicate
    orig_before = client.get(f"/api/v1/invoices/{orig_id}", headers=headers).json()
    assert orig_before["status"] == "awaiting_approval"
    orig_dup_of_before = S().query(Invoice.duplicate_of).filter(Invoice.id == UUID(orig_id)).scalar()
    assert orig_dup_of_before is None, f"Original must never have duplicate_of set, got {orig_dup_of_before}"

    # 3. Reject the duplicate via duplicate_invoice exception action='reject'
    dup_exc_id = dup_exs_open[0]["id"]
    r_rej = client.post(
        f"/api/v1/exceptions/{dup_exc_id}/actions",
        json={"action": "reject", "comment": "Duplicate of earlier upload — rejecting copy"},
        headers=headers,
    )
    assert r_rej.status_code == 200, f"Reject duplicate failed: {r_rej.status_code} {r_rej.text}"
    d1_after_rej = client.get(f"/api/v1/invoices/{dup_id}", headers=headers).json()
    assert d1_after_rej["status"] == "rejected", f"Rejected duplicate must have status rejected, got {d1_after_rej['status']}"

    # 4. Approve the original -> must succeed (200), never 400 duplicate_of
    r_app = client.post(f"/api/v1/invoices/{orig_id}/approve", json={}, headers=headers)
    assert r_app.status_code == 200, f"Approving original failed: {r_app.status_code} {r_app.text}"
    assert r_app.json()["status"] == "approved"

    # 5. Pay the original -> must succeed (201) and mark original paid
    r_pay = client.post(
        "/api/v1/payments",
        params={
            "invoice_id": orig_id, "amount": str(orig_total), "currency": "MYR",
            "status": "paid", "method": "bank_transfer", "reference": "TT-DUP-ORIG-001",
        },
        headers=headers,
    )
    assert r_pay.status_code == 201, f"Paying original failed: {r_pay.status_code} {r_pay.text}"
    assert r_pay.json()["status"] == "paid"

    db = S()
    inv_orig = db.query(Invoice).filter(Invoice.id == UUID(orig_id)).first()
    inv_dup = db.query(Invoice).filter(Invoice.id == UUID(dup_id)).first()
    assert inv_orig.status == "paid"
    assert inv_orig.duplicate_of is None, f"Earliest invoice ended with duplicate_of={inv_orig.duplicate_of}"
    assert inv_dup.status == "rejected"
    assert str(inv_dup.duplicate_of) == str(inv_orig.id), "Rejected copy should point to original, never vice versa"
    orig_open = db.query(ExceptionRecord).filter(
        ExceptionRecord.invoice_id == inv_orig.id,
        ExceptionRecord.status.notin_(("resolved", "rejected")),
    ).all()
    assert orig_open == []
    db.close()


def test_check_duplicate_only_later_non_rejected_rules(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'unit.db'}", connect_args={"check_same_thread": False})
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = S()

    from app.models.org import Organization
    org = Organization(slug=f"u-{uuid4().hex[:6]}", name="Dup Unit Org")
    db.add(org)
    db.flush()
    sup = Supplier(org_id=org.id, display_name="Sinar Elektronik Sdn Bhd", is_active=True)
    db.add(sup)
    db.flush()

    t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)

    def mk(num, created):
        inv = Invoice(
            org_id=org.id, document_id=uuid4(), supplier_id=sup.id,
            invoice_number=num, invoice_number_norm="SCAN202612002",
            invoice_date=date(2026, 12, 1), currency="MYR",
            subtotal=Decimal("100.00"), tax=Decimal("10.00"), total=Decimal("110.00"), status="awaiting_approval",
            created_at=created,
        )
        db.add(inv)
        db.flush()
        return inv

    inv1 = mk("SCAN-202612-002", t0)
    inv2 = mk("SCAN-202612-002", t0 + timedelta(minutes=5))
    inv3 = mk("SCAN-202612-002", t0 + timedelta(minutes=10))
    db.commit()

    # Earliest never flagged
    assert check_duplicate_invoice(db, inv1)["hard_block"] is False
    # Second flagged against first (earliest)
    r2 = check_duplicate_invoice(db, inv2)
    assert r2["hard_block"] is True and r2["best_match_id"] == str(inv1.id)
    # Third also flagged against FIRST (not second)
    r3 = check_duplicate_invoice(db, inv3)
    assert r3["hard_block"] is True and r3["best_match_id"] == str(inv1.id)

    # Reject inv2 -> checking inv1 still not duplicate; inv3 matches inv1 (non-rejected earlier)
    inv2.status = "rejected"
    db.commit()
    assert check_duplicate_invoice(db, inv1)["hard_block"] is False
    r3b = check_duplicate_invoice(db, inv3)
    assert r3b["hard_block"] is True and r3b["best_match_id"] == str(inv1.id)

    # Reject inv1 too -> inv3 now has no non-rejected earlier original -> not duplicate
    inv1.status = "rejected"
    db.commit()
    assert check_duplicate_invoice(db, inv3)["hard_block"] is False

    # Stale duplicate_of on the EARLIEST invoice (pointing to later copy inv3) is cleared
    inv1.status = "awaiting_approval"
    inv1.duplicate_of = inv3.id  # simulate stale bad pointer stamped on earliest from old bug
    db.commit()
    apply_record_control_checks(db, inv1, include_missing=False)
    assert inv1.duplicate_of is None

    db.close()
    engine.dispose()
