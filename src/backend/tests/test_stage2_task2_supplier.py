"""Stage 2 Task 2 tests — supplier identity controls.

Covers:
  - SST/tax ID exact -> exact normalised name -> rapidfuzz fuzzy order
  - Only exact identifier or exact name auto-links
  - Near-miss names ('Syner Elektronik', 'Sinar Elektronik Trading') raise unknown_supplier
    with reason 'Name resembles existing supplier X — possible impersonation' (controller) and never link
  - Name vs SST pointing to different suppliers -> identifiers disagree exception
  - PO belonging to different supplier -> supplier_mismatch exception
  - No fallback to supplier's latest open PO when PO number missing -> missing_po exception
  - bank_detail_change exception (controller only) when bank account differs from stored fingerprint
"""
from datetime import date, datetime, timezone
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
from app.models.invoice import Invoice, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.documents import create_invoice_from_document, save_uploaded_file
from app.services.supplier_identity import compute_bank_fingerprint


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

    r = client.post("/api/v1/auth/register", json={"email": "admin@t2.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@t2.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"t2-{uuid4().hex[:8]}", "name": "Test Mfg Sdn Bhd"}, headers=headers)
    org_id = UUID(r.json()["id"])

    # Set membership role to admin in case register assigned viewer
    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@t2.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))

    sinar = Supplier(org_id=org_id, display_name="Sinar Elektronik Sdn Bhd", sst_number="W10-1808-10000002", tax_id="CPT100002", is_active=True)
    berjaya = Supplier(org_id=org_id, display_name="Berjaya Precision Parts Sdn Bhd", sst_number="W10-1808-10000001", tax_id="CPT100001", is_active=True)
    bank_sup = Supplier(
        org_id=org_id, display_name="Bank Co Sdn Bhd", sst_number="W10-1808-10000003",
        bank_fingerprint=compute_bank_fingerprint("123456789012"), is_active=True,
    )
    db.add_all([sinar, berjaya, bank_sup])
    db.flush()

    def make_po(sup, po_number):
        po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number=po_number, status="issued", ordered_at=date(2026, 10, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("14750.00"))
        db.add(po)
        db.flush()
        pl = PurchaseOrderLine(po_id=po.id, line_no=1, description="Ball Bearing 6204-2RS", sku="BRG-6204", qty_ordered=Decimal("1500"), uom="pieces", unit_price=Decimal("14.75"), amount=Decimal("22125.00"))
        db.add(pl)
        db.flush()
        grn = GoodsReceipt(org_id=org_id, po_id=po.id, grn_number=f"GRN-{po_number}", received_at=datetime(2026, 10, 5, 10, 0))
        db.add(grn)
        db.flush()
        gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal("1500"), uom="pieces")
        db.add(gl)
        db.flush()
        db.add(QualityInspection(grn_line_id=gl.id, qty_inspected=Decimal("1500"), qty_accepted=Decimal("1500"), qty_rejected=Decimal("0"), qty_pending=Decimal("0"), inspection_date=date(2026, 10, 5)))
        db.commit()
        return po

    po_sinar = make_po(sinar, "PO-SINAR-1")
    po_berjaya = make_po(berjaya, "PO-BERJAYA-1")
    ids = {
        "org_id": org_id, "sinar_id": sinar.id, "berjaya_id": berjaya.id, "bank_sup_id": bank_sup.id,
        "po_sinar_id": po_sinar.id, "po_berjaya_id": po_berjaya.id,
    }
    db.close()

    yield client, S, tmp_path, headers, ids
    app.dependency_overrides.pop(get_db, None)


def _write_pdf(tmp_path, name_lines: list[str], filename="inv.pdf") -> bytes:
    p = tmp_path / filename
    c = canvas.Canvas(str(p))
    y = 790
    for ln in name_lines:
        c.setFont("Helvetica", 10)
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return p.read_bytes()


def _extract(client, S, tmp_path, headers, org_id, lines, filename="inv.pdf"):
    raw = _write_pdf(tmp_path, lines, filename)
    r = client.post("/api/v1/documents/upload", files={"file": (filename, raw, "application/pdf")}, headers=headers)
    assert r.status_code in (200, 201), r.text
    doc_id = r.json()["id"]
    db = S()
    inv = create_invoice_from_document(
        db=db, org_id=org_id, document_id=UUID(doc_id), use_llm_fallback=False,
    )
    iid = str(inv.id)
    db.close()
    return iid


def _excs(S, inv_id):
    db = S()
    exs = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id)).all()
    out = [(e.type, e.reason, e.assigned_role, e.status) for e in exs]
    db.close()
    return out


def _inv_state(S, inv_id):
    db = S()
    inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).first()
    st, sid, pid = inv.status, inv.supplier_id, inv.po_id
    db.close()
    return st, sid, pid


def _base_lines(sup_name, sst=None, po="PO-SINAR-1"):
    lines = [
        f"{sup_name}",
        "TAX INVOICE",
    ]
    if sst:
        lines.append(f"SST No: {sst}")
    lines += [
        "Invoice No: INV-T2-1001",
        "Date: 2026-12-23",
        "Due Date: 2027-01-22",
    ]
    if po:
        lines.append(f"PO No: {po}")
    lines += [
        "Description Qty UOM Unit Price Amount",
        "Ball Bearing 6204-2RS 1200 pieces 14.75 17700.00",
        "Subtotal: RM 17700.00",
        "Total: RM 17700.00",
    ]
    return lines


def test_syner_lookalike_with_sinar_sst_and_po_not_linked(env):
    client, S, tmp_path, headers, ids = env
    lines = _base_lines("Syner Elektronik Sdn Bhd", sst="W10-1808-10000002", po="PO-SINAR-1")
    lines[7] = "Invoice No: INV-SYNER-1"  # unique number
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "syner.pdf")

    st, sid, pid = _inv_state(S, inv_id)
    assert sid is None, f"Syner must NOT auto-link to a supplier (got supplier_id={sid})"
    assert sid != ids["sinar_id"]
    assert st == "exception", f"Syner invoice must end in exception status, got {st}"

    exs = _excs(S, inv_id)
    unk = [e for e in exs if e[0] == "unknown_supplier"]
    assert unk, f"Expected unknown_supplier exception, got {exs}"
    assert any("resembles existing supplier" in e[1] and "Sinar Elektronik Sdn Bhd" in e[1] and "possible impersonation" in e[1] for e in unk)
    assert all(e[2] == "controller" for e in unk)

    # Processing via /process must NOT turn it into awaiting_approval or link to Sinar
    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200
    st2, sid2, _ = _inv_state(S, inv_id)
    assert st2 == "exception"
    assert sid2 is None
    # Specific impersonation reason must not be clobbered by /process generic fallback
    exs_after = _excs(S, inv_id)
    unk_after = [e for e in exs_after if e[0] == "unknown_supplier"]
    assert unk_after and any("impersonation" in e[1] for e in unk_after), f"Impersonation reason lost after /process: {exs_after}"


def test_sinar_exact_match_links_cleanly_and_matches_awaiting_approval(env):
    client, S, tmp_path, headers, ids = env
    lines = _base_lines("Sinar Elektronik Sdn Bhd", sst="W10-1808-10000002", po="PO-SINAR-1")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "sinar.pdf")

    st, sid, pid = _inv_state(S, inv_id)
    assert sid == ids["sinar_id"], f"Sinar should link by exact SST/name, got {sid}"
    assert pid == ids["po_sinar_id"]
    exs = _excs(S, inv_id)
    assert not [e for e in exs if e[0] in ("unknown_supplier", "supplier_mismatch", "bank_detail_change")], f"Unexpected supplier exceptions: {exs}"

    r = client.post(f"/api/v1/invoices/{inv_id}/process", json={}, headers=headers)
    assert r.status_code == 200
    assert _inv_state(S, inv_id)[0] == "awaiting_approval"


def test_sinar_elektronik_trading_near_miss_not_auto_linked(env):
    client, S, tmp_path, headers, ids = env
    # No SST line on this one — pure fuzzy name lookalike
    lines = _base_lines("Sinar Elektronik Trading", sst=None, po="PO-SINAR-1")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "trading.pdf")

    st, sid, _ = _inv_state(S, inv_id)
    assert sid != ids["sinar_id"], "Sinar Elektronik Trading must NOT auto-link to Sinar Elektronik Sdn Bhd"
    exs = _excs(S, inv_id)
    assert any(e[0] == "unknown_supplier" and "impersonation" in e[1] for e in exs), f"Expected impersonation unknown_supplier: {exs}"


def test_name_and_sst_point_to_different_suppliers_disagree_exception(env):
    client, S, tmp_path, headers, ids = env
    # Name exact matches Berjaya, SST belongs to Sinar
    lines = _base_lines("Berjaya Precision Parts Sdn Bhd", sst="W10-1808-10000002", po=None)
    lines.append("PO No: PO-BERJAYA-1")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "disagree.pdf")

    st, sid, _ = _inv_state(S, inv_id)
    assert sid is None, "Must not auto-link when name and SST identify different suppliers"
    exs = _excs(S, inv_id)
    assert any("disagree" in e[1].lower() for e in exs), f"Expected identifiers disagree reason, got {exs}"
    assert st == "exception"


def test_po_belongs_to_different_supplier_raises_supplier_mismatch(env):
    client, S, tmp_path, headers, ids = env
    # Sinar invoice (exact) but PO belongs to Berjaya
    lines = _base_lines("Sinar Elektronik Sdn Bhd", sst="W10-1808-10000002", po="PO-BERJAYA-1")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "pomis.pdf")

    st, sid, _ = _inv_state(S, inv_id)
    exs = _excs(S, inv_id)
    assert any(e[0] == "supplier_mismatch" for e in exs), f"Expected supplier_mismatch exception, got {exs}"
    assert st == "exception"
    assert sid != ids["berjaya_id"]


def test_missing_po_does_not_auto_link_supplier_latest_open_po(env):
    client, S, tmp_path, headers, ids = env
    lines = _base_lines("Sinar Elektronik Sdn Bhd", sst="W10-1808-10000002", po=None)
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "nopo.pdf")

    st, sid, pid = _inv_state(S, inv_id)
    assert sid == ids["sinar_id"]
    assert pid is None, f"Must NOT fallback to supplier's latest open PO; got po_id={pid}"
    exs = _excs(S, inv_id)
    assert any(e[0] == "missing_po" for e in exs), f"Expected missing_po exception, got {exs}"


def test_bank_detail_change_raised_and_controller_only(env):
    client, S, tmp_path, headers, ids = env
    # Different bank account than stored fingerprint (sha256 of 123456789012)
    lines = _base_lines("Bank Co Sdn Bhd", sst="W10-1808-10000003", po=None)
    lines.append("Bank Account No: 987654321099")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "bankdiff.pdf")

    exs = _excs(S, inv_id)
    bdiff = [e for e in exs if e[0] == "bank_detail_change"]
    assert bdiff, f"Expected bank_detail_change exception, got {exs}"
    assert bdiff[0][2] == "controller"
    assert _inv_state(S, inv_id)[0] == "exception"

    # Manager cannot resolve it even with invoice approve action on exception
    db = S()
    from app.models.user import User, UserMembership
    # Register manager via API and set role
    db.close()
    client.post("/api/v1/auth/register", json={"email": "mgr_t2@test.com", "full_name": "Mgr", "password": "pass1234"})
    mtok = client.post("/api/v1/auth/login", json={"email": "mgr_t2@test.com", "password": "pass1234"}).json()["access_token"]
    mheaders = {"Authorization": f"Bearer {mtok}"}
    db = S()
    mu = db.query(User).filter(User.email == "mgr_t2@test.com").first()
    mu.role = "manager"
    for m in db.query(UserMembership).filter(UserMembership.user_id == mu.id).all():
        m.org_id = ids["org_id"]
        m.role = "manager"
    db.commit()
    db.close()

    exc_id = None
    db = S()
    exc_id = str(db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == UUID(inv_id), ExceptionRecord.type == "bank_detail_change").first().id)
    db.close()

    rm = client.post(f"/api/v1/exceptions/{exc_id}/actions?action=approve&comment=looks%20ok", json={}, headers=mheaders)
    assert rm.status_code >= 400, "Manager must not resolve bank_detail_change (controller only)"

    # Controller can resolve
    rc = client.post(f"/api/v1/exceptions/{exc_id}/actions?action=approve&comment=verified%20bank%20change", json={}, headers=headers)
    assert rc.status_code == 200, rc.text


def test_matching_bank_account_does_not_raise_bank_detail_change(env):
    client, S, tmp_path, headers, ids = env
    lines = _base_lines("Bank Co Sdn Bhd", sst="W10-1808-10000003", po=None)
    lines.append("Bank Account No: 123456789012")
    inv_id = _extract(client, S, tmp_path, headers, ids["org_id"], lines, "banksame.pdf")
    exs = _excs(S, inv_id)
    assert not [e for e in exs if e[0] == "bank_detail_change"], f"Unexpected bank_detail_change: {exs}"
