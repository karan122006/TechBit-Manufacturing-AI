"""Stage 2 Task 3 tests — zero false accepts via extraction gate.

An invoice may skip human review only if all 6 deterministic checks pass.
Anything else -> extraction_review status + extraction_uncertainty exception listing failed check(s).
"""
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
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
from app.services.documents import create_invoice_from_document
from app.services.extraction_gate import evaluate_extraction_gate


def _fld(val, conf="0.99", status="validated", source="ocr"):
    return {"value": val, "confidence": Decimal(str(conf)), "validation_status": status, "source": source}


def _clean_gate_args():
    fields = {
        "invoice_number": _fld("INV-1"), "supplier_name": _fld("Test Supplier Sdn Bhd"),
        "invoice_date": _fld("2026-12-01"), "due_date": _fld("2026-12-31"),
        "po_number": _fld("PO-1"), "subtotal": _fld(Decimal("100.00")),
        "tax": _fld(Decimal("6.00")), "total": _fld(Decimal("106.00")),
    }
    lines = [{"qty": Decimal("10"), "unit_price": Decimal("10.00"), "amount": Decimal("100.00")}]
    return fields, lines


def test_gate_unit_six_rules():
    # Valid baseline passes when PO checks pass
    f, l = _clean_gate_args()
    passed, failures, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert passed is True and failures == []

    # 1. Line amount != qty x price
    f, l = _clean_gate_args()
    l[0]["amount"] = Decimal("105.00")
    f["subtotal"] = _fld(Decimal("105.00"))
    f["total"] = _fld(Decimal("111.30"))
    f["tax"] = _fld(Decimal("6.30"))
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert ok is False and any("qty" in x.lower() and "price" in x.lower() for x in fails)

    # 2. Lines sum != subtotal
    f, l = _clean_gate_args()
    f["subtotal"] = _fld(Decimal("95.00"))
    f["tax"] = _fld(Decimal("5.70"))
    f["total"] = _fld(Decimal("100.70"))
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert ok is False and any("subtotal" in x.lower() for x in fails)

    # 3. Subtotal + tax != total
    f, l = _clean_gate_args()
    f["total"] = _fld(Decimal("120.00"))
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert ok is False and any("total" in x.lower() for x in fails)

    # 4. Invalid SST rate (3.5% or 7.5%)
    f, l = _clean_gate_args()
    f["tax"] = _fld(Decimal("35.00"))
    f["total"] = _fld(Decimal("135.00"))
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert ok is False and any("sst" in x.lower() or "tax" in x.lower() for x in fails)

    # 5. PO not exists / PO belongs to different supplier
    f, l = _clean_gate_args()
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=False, po_supplier_match=None)
    assert ok is False and any("po" in x.lower() for x in fails)
    f, l = _clean_gate_args()
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=False)
    assert ok is False and any("supplier" in x.lower() and "po" in x.lower() for x in fails)

    # 6. Core field confidence below threshold
    f, l = _clean_gate_args()
    f["total"] = _fld(Decimal("106.00"), conf="0.60")
    ok, fails, _ = evaluate_extraction_gate(f, l, "digital_pdf", po_exists=True, po_supplier_match=True)
    assert ok is False and any("confidence" in x.lower() or "total" in x.lower() for x in fails)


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

    client.post("/api/v1/auth/register", json={"email": "admin@t3.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@t3.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"t3-{uuid4().hex[:8]}", "name": "Test Mfg Sdn Bhd"}, headers=headers)
    org_id = UUID(r.json()["id"])

    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@t3.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))

    sup = Supplier(org_id=org_id, display_name="Gate Supplier Sdn Bhd", sst_number="W10-1808-99999999", is_active=True)
    db.add(sup)
    db.flush()

    po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-GATE-1", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("100.00"))
    db.add(po)
    db.flush()
    pl = PurchaseOrderLine(po_id=po.id, line_no=1, description="Widget", sku="W-1", qty_ordered=Decimal("10"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("100.00"))
    db.add(pl)
    db.flush()
    grn = GoodsReceipt(org_id=org_id, po_id=po.id, grn_number="GRN-GATE-1", received_at=datetime(2026, 12, 2, 9, 0))
    db.add(grn)
    db.flush()
    gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal("10"), uom="pieces")
    db.add(gl)
    db.flush()
    db.add(QualityInspection(grn_line_id=gl.id, qty_inspected=Decimal("10"), qty_accepted=Decimal("10"), qty_rejected=Decimal("0"), qty_pending=Decimal("0"), inspection_date=date(2026, 12, 2)))
    db.commit()
    ids = {"org_id": org_id, "sup_id": sup.id, "po_id": po.id}
    db.close()

    yield client, S, tmp_path, headers, ids
    app.dependency_overrides.pop(get_db, None)


def _run_pdf(client, S, tmp_path, org_id, lines, fname="g.pdf"):
    p = tmp_path / fname
    c = canvas.Canvas(str(p))
    y = 790
    for ln in lines:
        c.setFont("Helvetica", 10)
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    from app.services.documents import save_uploaded_file
    db = S()
    doc = save_uploaded_file(db, org_id, fname, "application/pdf", p.read_bytes())
    inv = create_invoice_from_document(db=db, org_id=org_id, document_id=doc.id, use_llm_fallback=False)
    iid = str(inv.id)
    db.close()
    return iid


def _clean_lines(po="PO-GATE-1"):
    out = [
        "Gate Supplier Sdn Bhd", "TAX INVOICE",
        "Invoice No: INV-G-1001", "Date: 2026-12-03",
    ]
    if po:
        out.append(f"PO No: {po}")
    out += [
        "Description Qty UOM Unit Price Amount",
        "Widget 10 pieces 10.00 100.00",
        "Subtotal: RM 100.00",
        "SST 10%: RM 10.00",
        "Total: RM 110.00",
    ]
    return out


def _unc_exc(S, inv_id):
    db = S()
    rows = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id), ExceptionRecord.type == "extraction_uncertainty").all()
    out = [(r.reason, r.status) for r in rows]
    db.close()
    return out


def _inv_status(S, inv_id):
    db = S()
    st = db.query(Invoice.status).filter(Invoice.id == UUID(inv_id)).scalar()
    db.close()
    return st


def test_clean_invoice_skips_review_and_awaiting_approval(env):
    client, S, tmp_path, headers, ids = env
    lines = _clean_lines()
    lines[3] = "Date: 2026-12-03"
    # Add Due Date for clean terms consistency
    lines.insert(4, "Due Date: 2027-01-02")
    inv_id = _run_pdf(client, S, tmp_path, ids["org_id"], lines, "clean_g.pdf")
    assert _inv_status(S, inv_id) != "extraction_review"
    assert not _unc_exc(S, inv_id), "Clean invoice must not create extraction_uncertainty exception"

    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_approval"


def test_line_math_failure_goes_review_and_uncertainty_exception(env):
    client, S, tmp_path, headers, ids = env
    lines = _clean_lines()
    # Widget 10 @ 10 = 100 but amount says 110; subtotal 110, total 116.60 -> line math fails
    lines[6] = "Widget 10 pieces 10.00 110.00"
    lines[7] = "Subtotal: RM 110.00"
    lines[8] = "SST 10%: RM 11.00"
    lines[9] = "Total: RM 121.00"
    inv_id = _run_pdf(client, S, tmp_path, ids["org_id"], lines, "badline.pdf")

    assert _inv_status(S, inv_id) == "extraction_review"
    uex = _unc_exc(S, inv_id)
    assert uex and uex[0][1] == "open", f"Expected open extraction_uncertainty exception, got {uex}"
    assert "line" in uex[0][0].lower() or "amount" in uex[0][0].lower()

    # Cannot approve or match while in extraction_review
    r_app = client.post(f"/api/v1/invoices/{inv_id}/approve", json={}, headers=headers)
    assert r_app.status_code >= 400
    r_proc = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r_proc.status_code == 200
    assert _inv_status(S, inv_id) == "extraction_review"


def test_invalid_sst_rate_goes_review(env):
    client, S, tmp_path, headers, ids = env
    lines = _clean_lines()
    # Tax 7.30 (7.3% not valid SST rate), subtotal 100 + tax 7.30 = total 107.30 (total math passes)
    lines[7] = "Subtotal: RM 100.00"
    lines[8] = "SST: RM 7.30"
    lines[9] = "Total: RM 107.30"
    inv_id = _run_pdf(client, S, tmp_path, ids["org_id"], lines, "badtax.pdf")

    assert _inv_status(S, inv_id) == "extraction_review"
    uex = _unc_exc(S, inv_id)
    assert uex and ("tax" in uex[0][0].lower() or "sst" in uex[0][0].lower()), f"Reason should list tax rate failure: {uex}"


def test_unknown_po_number_goes_review_with_uncertainty(env):
    client, S, tmp_path, headers, ids = env
    lines = _clean_lines(po="PO-NONEXISTENT-99")
    inv_id = _run_pdf(client, S, tmp_path, ids["org_id"], lines, "badpo.pdf")

    assert _inv_status(S, inv_id) == "extraction_review"
    uex = _unc_exc(S, inv_id)
    assert uex, "Expected extraction_uncertainty exception for missing PO at gate"


def test_human_field_correction_resolves_uncertainty_and_allows_match(env):
    client, S, tmp_path, headers, ids = env
    # Subtotal misread as 90 instead of 100 (line sum = 100, total = 90 -> both subtotal & total off by 10)
    lines = _clean_lines()
    lines[7] = "Subtotal: RM 90.00"
    lines[8] = "Tax: RM 0.00"
    lines[9] = "Total: RM 90.00"
    inv_id = _run_pdf(client, S, tmp_path, ids["org_id"], lines, "submis.pdf")
    assert _inv_status(S, inv_id) == "extraction_review"
    assert _unc_exc(S, inv_id)

    # Correct subtotal & total via review endpoint
    r1 = client.put(f"/api/v1/invoices/{inv_id}/fields/subtotal?value=100.00", json={}, headers=headers)
    assert r1.status_code == 200, r1.text
    r2 = client.put(f"/api/v1/invoices/{inv_id}/fields/total?value=100.00", json={}, headers=headers)
    assert r2.status_code == 200, r2.text

    # Gate should now pass after human corrections -> extraction_uncertainty resolved
    uex = _unc_exc(S, inv_id)
    assert all(st == "resolved" for _, st in uex), f"extraction_uncertainty still open after valid corrections: {uex}"

    r_proc = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r_proc.status_code == 200
    assert _inv_status(S, inv_id) in ("awaiting_approval", "exception"), f"Expected reviewed invoice to process, got {_inv_status(S, inv_id)}"
