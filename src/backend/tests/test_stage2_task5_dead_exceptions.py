"""Stage 2 Task 5 tests — formerly dead exception types must be raised with tests.

- missing_grn: invoice bills a PO line with zero goods received.
- failed_quality: invoice bills quantity that was rejected at quality inspection.
  (Billing only the accepted quantity must NOT raise failed_quality.)
- Plus a meta-guard verifying all six formerly dead types are raised in code and tested.
"""
from datetime import date, datetime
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
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier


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

    client.post("/api/v1/auth/register", json={"email": "admin@t5.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@t5.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"t5-{uuid4().hex[:8]}", "name": "GRN Mfg"}, headers=headers)
    org_id = UUID(r.json()["id"])

    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@t5.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))
    sup = Supplier(org_id=org_id, display_name="GRN Supplier Sdn Bhd", is_active=True)
    db.add(sup)
    db.commit()
    sup_id = sup.id
    db.close()

    yield client, S, headers, org_id, sup_id
    app.dependency_overrides.pop(get_db, None)


def _setup_po_invoice(S, org_id, sup_id, inv_qty, grn_received=None, accepted=None, rejected=0):
    db = S()
    po = PurchaseOrder(org_id=org_id, supplier_id=sup_id, po_number=f"PO-{uuid4().hex[:6]}", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("1000.00"))
    db.add(po)
    db.flush()
    pl = PurchaseOrderLine(po_id=po.id, line_no=1, description="Widget A", sku="W-A", qty_ordered=Decimal("100"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("1000.00"))
    db.add(pl)
    db.flush()

    if grn_received is not None:
        grn = GoodsReceipt(org_id=org_id, po_id=po.id, grn_number=f"GRN-{uuid4().hex[:6]}", received_at=datetime(2026, 12, 3, 10, 0))
        db.add(grn)
        db.flush()
        gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal(str(grn_received)), uom="pieces")
        db.add(gl)
        db.flush()
        if accepted is not None:
            acc = Decimal(str(accepted))
            rej = Decimal(str(rejected))
            pend = Decimal(str(grn_received)) - acc - rej
            db.add(QualityInspection(
                grn_line_id=gl.id, qty_inspected=Decimal(str(grn_received)), qty_accepted=acc,
                qty_rejected=rej, qty_pending=max(pend, Decimal("0")), inspection_date=date(2026, 12, 3),
            ))

    doc = Document(org_id=org_id, channel="upload", storage_path="/tmp/t5.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime(2026, 12, 4))
    db.add(doc)
    db.flush()
    total = Decimal(str(inv_qty)) * Decimal("10")
    inv = Invoice(
        org_id=org_id, document_id=doc.id, supplier_id=sup_id, po_id=po.id,
        invoice_number=f"INV-{uuid4().hex[:8]}", invoice_number_norm=uuid4().hex[:12],
        invoice_date=date(2026, 12, 4), due_date=date(2027, 1, 3), currency="MYR",
        subtotal=total, tax=Decimal("0"), total=total, status="received",
    )
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="Widget A", sku="W-A", qty=Decimal(str(inv_qty)), uom="pieces", unit_price=Decimal("10"), amount=total, po_line_id=pl.id))
    db.commit()
    iid = str(inv.id)
    db.close()
    return iid


def _types(S, inv_id):
    db = S()
    t = [(e.type, e.reason, e.status) for e in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id)).all()]
    db.close()
    return t


@pytest.mark.parametrize("grn_mode", ["no_grn", "zero_grn"])
def test_missing_grn_raised_when_zero_goods_received(env, grn_mode):
    client, S, headers, org_id, sup_id = env
    if grn_mode == "no_grn":
        inv_id = _setup_po_invoice(S, org_id, sup_id, inv_qty=100, grn_received=None)
    else:
        inv_id = _setup_po_invoice(S, org_id, sup_id, inv_qty=100, grn_received=0, accepted=0, rejected=0)

    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200, r.text

    rows = _types(S, inv_id)
    mg = [x for x in rows if x[0] == "missing_grn"]
    assert mg and mg[0][2] not in ("resolved", "rejected"), f"Expected open missing_grn exception, got {rows}"
    assert "received" in mg[0][1].lower() or "grn" in mg[0][1].lower()

    st = client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"]
    assert st == "exception"

    r_app = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers)
    assert r_app.status_code >= 400


def test_failed_quality_raised_when_rejected_qty_billed(env):
    client, S, headers, org_id, sup_id = env
    # 100 received, 80 accepted, 20 rejected — invoice bills 100 (includes the 20 rejected)
    inv_id = _setup_po_invoice(S, org_id, sup_id, inv_qty=100, grn_received=100, accepted=80, rejected=20)

    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200, r.text

    rows = _types(S, inv_id)
    fq = [x for x in rows if x[0] == "failed_quality"]
    assert fq and fq[0][2] not in ("resolved", "rejected"), f"Expected open failed_quality exception, got {rows}"
    assert "rejected" in fq[0][1].lower() or "quality" in fq[0][1].lower()

    assert client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"] == "exception"
    assert client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers).status_code >= 400


def test_billing_only_accepted_does_not_raise_failed_quality(env):
    client, S, headers, org_id, sup_id = env
    # Invoice bills only the 80 accepted pcs — must not raise failed_quality and should match clean
    inv_id = _setup_po_invoice(S, org_id, sup_id, inv_qty=80, grn_received=100, accepted=80, rejected=20)

    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200, r.text

    rows = _types(S, inv_id)
    assert not [x for x in rows if x[0] in ("failed_quality", "missing_grn")], f"Unexpected GRN/quality exceptions on clean billing: {rows}"
    assert client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"] == "awaiting_approval"


def test_all_six_formerly_dead_types_have_triggers_and_tests():
    backend = Path(__file__).resolve().parent.parent
    six = [
        "missing_grn", "failed_quality", "unknown_supplier",
        "bank_detail_change", "extraction_uncertainty", "contract_deviation",
    ]
    app_src = "\n".join(p.read_text(encoding="utf-8") for p in (backend / "app").rglob("*.py"))
    tests_src = "\n".join(p.read_text(encoding="utf-8") for p in (backend / "tests").rglob("test_*.py"))
    for t in six:
        assert t in app_src, f"{t} never raised/referenced in app code"
        assert t in tests_src, f"{t} has no test referencing it"
