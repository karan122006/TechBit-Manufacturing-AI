"""Item 1 tests — printed SST rate vs tax amount and 6% service tax on goods -> incorrect_tax, never awaiting_approval."""
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Invoice
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.documents import create_invoice_from_document, save_uploaded_file
from app.services.tax_validation import extract_printed_tax_rate, validate_invoice_tax_and_math


def test_pure_tax_validation_printed_rate_disagreement():
    # User example: "SST 6%: RM 0.00" on subtotal 1000
    res = validate_invoice_tax_and_math(
        {"subtotal": Decimal("1000"), "tax": Decimal("0.00"), "total": Decimal("1000.00"), "tax_rate": Decimal("0.06")},
        [{"line_no": 1, "description": "Consulting Service", "qty": Decimal("10"), "unit_price": Decimal("100"), "uom": "hours", "amount": Decimal("1000")}],
    )
    assert res["valid"] is False
    assert "incorrect_tax" in [i["type"] for i in res["issues"]]

    # Printed 10% but tax 60 (implied 6% passes old allowed-rate check, printed 10% disagrees!)
    res2 = validate_invoice_tax_and_math(
        {"subtotal": Decimal("1000"), "tax": Decimal("60.00"), "total": Decimal("1060.00")},
        [{"line_no": 1, "description": "Consulting Service", "qty": Decimal("10"), "unit_price": Decimal("100"), "uom": "hours", "amount": Decimal("1000")}],
        printed_tax_rate="10%",
    )
    assert res2["valid"] is False
    assert any(i["type"] == "incorrect_tax" and "disagree" in i["detail"].lower() for i in res2["issues"])


def test_extract_printed_tax_rate():
    assert extract_printed_tax_rate("SST 6%: RM 0.00") == Decimal("0.06")
    assert extract_printed_tax_rate("SST 10%: RM 7,750.00") == Decimal("0.10")
    assert extract_printed_tax_rate("Service Tax 6%") == Decimal("0.06")
    assert extract_printed_tax_rate("SST (8%): RM 80.00") == Decimal("0.08")
    assert extract_printed_tax_rate("Total RM 100.00") is None


@pytest.fixture
def env(tmp_path):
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
    client.post("/api/v1/auth/register", json={"email": "admin@fix1.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@fix1.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"fix1-{uuid4().hex[:8]}", "name": "Tax Mfg"}, headers=headers)
    org_id = UUID(r.json()["id"])

    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@fix1.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))
    sup = Supplier(org_id=org_id, display_name="Tax Parts Sdn Bhd", sst_number="W10-1808-55555555", is_active=True)
    db.add(sup)
    db.flush()

    # Goods PO line (1000 @ 1.00 or 100 @ 10) and service PO line (10 hours @ 100)
    po_goods = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-GOODS-100", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("1000.00"))
    po_svc = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-SVC-100", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("1000.00"))
    db.add_all([po_goods, po_svc])
    db.flush()
    pl_g = PurchaseOrderLine(po_id=po_goods.id, line_no=1, description="Brake Pad Set Front", sku="BP-F", qty_ordered=Decimal("100"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("1000.00"))
    pl_s = PurchaseOrderLine(po_id=po_svc.id, line_no=1, description="Maintenance Service", sku="SVC-M", qty_ordered=Decimal("10"), uom="hours", unit_price=Decimal("100"), amount=Decimal("1000.00"))
    db.add_all([pl_g, pl_s])
    db.flush()

    for po, pl, qty, uom in ((po_goods, pl_g, "100", "pieces"), (po_svc, pl_s, "10", "hours")):
        grn = GoodsReceipt(org_id=org_id, po_id=po.id, grn_number=f"GRN-{po.po_number}", received_at=datetime(2026, 12, 2, 10, 0))
        db.add(grn)
        db.flush()
        gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal(qty), uom=uom)
        db.add(gl)
        db.flush()
        db.add(QualityInspection(grn_line_id=gl.id, qty_inspected=Decimal(qty), qty_accepted=Decimal(qty), qty_rejected=Decimal("0"), qty_pending=Decimal("0"), inspection_date=date(2026, 12, 2)))
    db.commit()
    ids = {"org_id": org_id, "sup_id": sup.id, "po_goods": po_goods.id, "po_svc": po_svc.id}
    db.close()

    yield client, S, tmp_path, headers, ids
    app.dependency_overrides.pop(get_db, None)


def _pdf_bytes(lines):
    import io
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 790
    for ln in lines:
        c.setFont("Helvetica", 10)
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return buf.getvalue()


def _ingest(client, S, org_id, lines, fname):
    raw = _pdf_bytes(lines)
    doc = save_uploaded_file(S(), org_id, fname, "application/pdf", raw)
    db = S()
    inv = create_invoice_from_document(db=db, org_id=org_id, document_id=doc.id, use_llm_fallback=False)
    iid = str(inv.id)
    db.close()
    return iid


def _state(S, iid):
    db = S()
    inv = db.query(Invoice).filter(Invoice.id == UUID(iid)).first()
    st, tr = inv.status, inv.tax_rate
    exs = [(e.type, e.reason, e.status) for e in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(iid)).all()]
    db.close()
    return st, tr, exs


def test_sst6_zero_amount_on_service_never_awaiting_approval(env):
    client, S, tmp_path, headers, ids = env
    # Service lines (6% would be valid IF tax amount were 60) — here printed SST 6% but tax RM 0.00
    # subtotal 1000 + tax 0 = total 1000 -> arithmetic gate alone would pass and match cleanly -> old code awaiting_approval
    lines = [
        "Tax Parts Sdn Bhd", "TAX INVOICE", "Invoice No: INV-TAX-001",
        "Date: 2026-12-10", "Due Date: 2027-01-09", "PO No: PO-SVC-100",
        "Description Qty UOM Unit Price Amount",
        "Maintenance Service 10 hours 100.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 0.00", "Total: RM 1000.00",
    ]
    inv_id = _ingest(client, S, ids["org_id"], lines, "sst6zero.pdf")

    st, tr, exs = _state(S, inv_id)
    assert str(tr) in ("0.06", "0.06000"), f"tax_rate column not saved: {tr}"
    assert st == "exception", f"Should be exception right after extraction, got {st}"
    assert any(t == "incorrect_tax" and s == "open" for t, r, s in exs), f"Expected open incorrect_tax: {exs}"

    # /process must never set awaiting_approval
    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200
    assert client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"] == "exception"
    assert client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers).status_code >= 400


def test_service_tax_6pct_on_goods_lines_raises_incorrect_tax(env):
    client, S, tmp_path, headers, ids = env
    # 6% matches amount (60 on 1000) and total 1060 — old code passes implied 6% rate, but 6% is service tax on goods!
    lines = [
        "Tax Parts Sdn Bhd", "TAX INVOICE", "Invoice No: INV-TAX-GOODS",
        "Date: 2026-12-10", "Due Date: 2027-01-09", "PO No: PO-GOODS-100",
        "Description Qty UOM Unit Price Amount",
        "Brake Pad Set Front 100 pieces 10.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 60.00", "Total: RM 1060.00",
    ]
    inv_id = _ingest(client, S, ids["org_id"], lines, "svcgoods.pdf")

    st, tr, exs = _state(S, inv_id)
    assert st == "exception", f"6% service tax on goods must be exception, got {st}"
    assert any(t == "incorrect_tax" and s == "open" for t, r, s in exs), f"Expected incorrect_tax on goods: {exs}"
    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"] == "exception"
    assert client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers).status_code >= 400


def test_sst6_on_service_lines_matching_amount_allowed_clean(env):
    client, S, tmp_path, headers, ids = env
    # Proper 6% service tax on service lines: tax 60, total 1060 -> valid, matches clean to awaiting_approval
    lines = [
        "Tax Parts Sdn Bhd", "TAX INVOICE", "Invoice No: INV-TAX-SVC-OK",
        "Date: 2026-12-10", "Due Date: 2027-01-09", "PO No: PO-SVC-100",
        "Description Qty UOM Unit Price Amount",
        "Maintenance Service 10 hours 100.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 60.00", "Total: RM 1060.00",
    ]
    inv_id = _ingest(client, S, ids["org_id"], lines, "svcok.pdf")
    st, tr, exs = _state(S, inv_id)
    assert not [e for e in exs if e[0] == "incorrect_tax"], f"Valid 6% service tax on service lines flagged: {exs}"
    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200
    assert client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()["status"] == "awaiting_approval"


def test_manual_db_invoice_with_wrong_tax_cannot_process_or_approve_awaiting(env):
    client, S, tmp_path, headers, ids = env
    # Invoice manually linked with tax_rate 0.10 printed but tax=60 -> /process and /approve catch incorrect_tax
    from app.models.invoice import Document, InvoiceLine
    db = S()
    doc = Document(org_id=ids["org_id"], channel="upload", storage_path="/tmp/mt.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime(2026, 12, 10))
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=ids["org_id"], document_id=doc.id, supplier_id=ids["sup_id"], po_id=ids["po_svc"],
        invoice_number="INV-DB-BADTAX", invoice_number_norm="INVDBBADTAX", invoice_date=date(2026, 12, 10),
        currency="MYR", subtotal=Decimal("1000"), tax=Decimal("60"), tax_rate=Decimal("0.10"), total=Decimal("1060"), status="awaiting_approval",
    )
    db.add(inv)
    db.flush()
    from app.models.purchase_order import PurchaseOrderLine
    pl_s = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.po_id == ids["po_svc"]).first()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="Maintenance Service", qty=Decimal("10"), uom="hours", unit_price=Decimal("100"), amount=Decimal("1000"), po_line_id=pl_s.id))
    db.commit()
    iid = str(inv.id)
    db.close()

    # Direct /approve must refuse (tax check on record)
    r_app = client.post(f"/api/v1/invoices/{iid}/approve", json={}, headers=headers)
    assert r_app.status_code >= 400, f"Direct approve bypassed incorrect_tax: {r_app.text}"
    # /process must not set awaiting_approval and must raise incorrect_tax
    client.post(f"/api/v1/invoices/{iid}/process", json={}, headers=headers)
    st, tr, exs = _state(S, iid)
    assert st == "exception"
    assert any(t == "incorrect_tax" for t, r, s in exs)
