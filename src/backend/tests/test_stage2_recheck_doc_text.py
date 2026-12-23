"""Re-check must re-read stored document text (text layer / saved OCR text / OCR fallback)
and run the full tax check including printed-rate-vs-amount; ingestion stores printed tax_rate field."""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_db
from app.demo_data import build_scanned_pdf_bytes
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services import documents as docs_svc
from app.services import recheck_controls as rc
from app.services.documents import create_invoice_from_document, save_uploaded_file
from app.services.recheck_controls import run_controls_recheck


def _pdf_bytes(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 790
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return buf.getvalue()


@pytest.fixture
def world(tmp_path, monkeypatch):
    def _fake_uploads_dir(org_id):
        d = tmp_path / "uploads" / str(org_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(docs_svc, "get_uploads_dir", _fake_uploads_dir)
    (tmp_path / "uploads").mkdir(parents=True, exist_ok=True)

    engine = create_engine(f"sqlite:///{tmp_path / 'w.db'}", connect_args={"check_same_thread": False})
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
    client.post("/api/v1/auth/register", json={"email": "admin@rectext.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@rectext.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"rectext-{uuid4().hex[:8]}", "name": "Recheck Text Mfg"}, headers=headers)
    org_id = UUID(r.json()["id"])

    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@rectext.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))

    sup = Supplier(org_id=org_id, display_name="Tax Parts Sdn Bhd", sst_number="W10-1808-55555555", is_active=True)
    db.add(sup)
    db.flush()

    po_svc = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-RT-SVC", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("10000.00"))
    po_gds = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-RT-GDS", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("500000.00"))
    db.add_all([po_svc, po_gds])
    db.flush()
    db.add(PurchaseOrderLine(po_id=po_svc.id, line_no=1, description="Maintenance Service", sku="SVC-1", qty_ordered=Decimal("100"), uom="hours", unit_price=Decimal("100"), amount=Decimal("10000.00")))
    db.add(PurchaseOrderLine(po_id=po_gds.id, line_no=1, description="Hydraulic Hose 3/4 inch", sku="HH-34", qty_ordered=Decimal("5000"), uom="metres", unit_price=Decimal("45"), amount=Decimal("225000.00")))
    db.commit()

    ids = {"org_id": org_id, "sup_id": sup.id, "po_svc": po_svc.id, "po_gds": po_gds.id}

    def mk_stored_inv(
        inv_no: str,
        pdf_bytes: bytes,
        lines: list[dict],
        subtotal: str,
        tax: str,
        total: str,
        po_id,
        tax_rate=None,
        ocr_text=None,
        status="awaiting_approval",
    ):
        p = tmp_path / f"{inv_no}-{uuid4().hex[:6]}.pdf"
        p.write_bytes(pdf_bytes)
        doc = Document(
            org_id=org_id, channel="upload", storage_path=str(p), sha256=uuid4().hex,
            mime="application/pdf", received_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(doc)
        db.flush()
        if ocr_text is not None:
            setattr(doc, "ocr_text", ocr_text)

        inv_date = date(2026, 12, 23)
        due = inv_date + timedelta(days=30)
        inv = Invoice(
            org_id=org_id, document_id=doc.id, supplier_id=sup.id, po_id=po_id,
            invoice_number=inv_no, invoice_number_norm=inv_no.replace("-", ""),
            invoice_date=inv_date, due_date=due, payment_terms="Net 30", currency="MYR",
            subtotal=Decimal(subtotal), tax=Decimal(tax), tax_rate=Decimal(str(tax_rate)) if tax_rate is not None else None,
            total=Decimal(total), status=status,
        )
        db.add(inv)
        db.flush()
        for i, ln in enumerate(lines, start=1):
            db.add(InvoiceLine(invoice_id=inv.id, line_no=i, description=ln["description"], qty=Decimal(str(ln["qty"])), uom=ln.get("uom"), unit_price=Decimal(str(ln["unit_price"])), amount=Decimal(str(ln["amount"]))))
        po_num = "PO-RT-SVC" if po_id == po_svc.id else "PO-RT-GDS"
        fvals = {
            "invoice_number": inv_no, "supplier_name": "Tax Parts Sdn Bhd", "sst_number": "W10-1808-55555555",
            "invoice_date": inv_date.isoformat(), "due_date": due.isoformat(), "po_number": po_num,
            "subtotal": subtotal, "tax": tax, "total": total, "payment_terms": "Net 30",
        }
        for fn, fv in fvals.items():
            db.add(InvoiceField(invoice_id=inv.id, field=fn, value=fv, confidence=Decimal("0.990"), source="pdf_text", version=1, validation_status="validated"))
        db.commit()
        return inv.id, doc.id

    yield {"client": client, "headers": headers, "S": S, "ids": ids, "tmp_path": tmp_path, "mk_stored_inv": mk_stored_inv}
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def _open_types(db, inv_id):
    return {e.type for e in db.query(ExceptionRecord).filter(
        ExceptionRecord.invoice_id == inv_id,
        ExceptionRecord.status.notin_(("resolved", "rejected")),
    ).all()}


def _latest_tax_rate_field(db, inv_id):
    rows = db.query(InvoiceField).filter(InvoiceField.invoice_id == inv_id, InvoiceField.field == "tax_rate").order_by(InvoiceField.version.desc()).all()
    return rows[0] if rows else None


def test_recheck_reads_text_layer_for_printed_rate_check(world):
    lines = [{"description": "Maintenance Service", "qty": "10", "uom": "hours", "unit_price": "100", "amount": "1000.00"}]
    pdf = _pdf_bytes([
        "Tax Parts Sdn Bhd  SST No: W10-1808-55555555", "TAX INVOICE", "Invoice No: RT-DIG-1",
        "Date: 2026-12-23", "PO No: PO-RT-SVC",
        "Maintenance Service 10 hours 100.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 0.00", "Total: RM 1000.00",
    ])
    iid, did = world["mk_stored_inv"](
        "RT-DIG-1", pdf, lines, subtotal="1000.00", tax="0.00", total="1000.00",
        po_id=world["ids"]["po_svc"], tax_rate=None,
    )
    db = world["S"]()
    assert "incorrect_tax" not in _open_types(db, iid)

    summary = run_controls_recheck(db)

    inv = db.query(Invoice).filter_by(id=iid).first()
    doc = db.query(Document).filter_by(id=did).first()
    assert "incorrect_tax" in _open_types(db, iid), f"Expected open incorrect_tax from document text, open={_open_types(db, iid)}"
    assert inv.status == "exception"
    assert inv.tax_rate is not None and Decimal(str(inv.tax_rate)) == Decimal("0.06")
    trf = _latest_tax_rate_field(db, iid)
    assert trf is not None and Decimal(str(trf.value)) == Decimal("0.06")
    assert "SST 6%" in (getattr(doc, "ocr_text", None) or "")
    det = [d for d in summary["details"] if d["invoice_id"] == str(iid)][0]
    assert det.get("text_source") == "text_layer"
    db.close()


def test_recheck_uses_saved_ocr_text_without_calling_ocr(world, monkeypatch):
    lines = [{"description": "Maintenance Service", "qty": "10", "uom": "hours", "unit_price": "100", "amount": "1000.00"}]
    pdf = build_scanned_pdf_bytes(_pdf_bytes([
        "Tax Parts Sdn Bhd", "Invoice No: RT-SAVED-1", "Maintenance Service 10 hours 100.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 0.00", "Total: RM 1000.00",
    ]))
    saved = "Tax Parts Sdn Bhd\nInvoice No: RT-SAVED-1\nMaintenance Service 10 hours 100.00 1000.00\nSubtotal: RM 1000.00\nSST 6%: RM 0.00\nTotal: RM 1000.00\n"
    iid, _ = world["mk_stored_inv"](
        "RT-SAVED-1", pdf, lines, subtotal="1000.00", tax="0.00", total="1000.00",
        po_id=world["ids"]["po_svc"], tax_rate=None, ocr_text=saved,
    )

    def forbidden_ocr(*args, **kwargs):
        raise AssertionError("OCR must NOT run when document already has saved OCR text")

    monkeypatch.setattr(rc, "read_ocr_blocks_rapidocr", forbidden_ocr, raising=False)

    db = world["S"]()
    summary = run_controls_recheck(db)
    inv = db.query(Invoice).filter_by(id=iid).first()
    assert "incorrect_tax" in _open_types(db, iid)
    assert inv.status == "exception"
    assert Decimal(str(inv.tax_rate)) == Decimal("0.06")
    det = [d for d in summary["details"] if d["invoice_id"] == str(iid)][0]
    assert det.get("text_source") == "saved_ocr_text"
    db.close()


def test_recheck_ocr_fallback_and_scan001_cannot_be_approved(world):
    # Mirrors live SCAN-202612-001: image-only PDF printing "SST 6%: RM 0.00", goods lines, stored tax_rate NULL, tax 0.00
    pdf = build_scanned_pdf_bytes(_pdf_bytes([
        "Tax Parts Sdn Bhd", "TAX INVOICE", "Invoice No: SCAN-202612-001",
        "Date: 2026-12-23", "Due Date: 2027-01-22", "PO No: PO-RT-GDS",
        "Hydraulic Hose 3/4 inch 1500 metres 45.00 67500.00",
        "M6 Hex Socket Bolts 500 boxes 65.00 32500.00",
        "Subtotal: RM 100000.00", "SST 6%: RM 0.00", "Grand Total: RM 100000.00",
    ]))
    lines = [
        {"description": "Hydraulic Hose 3/4 inch", "qty": "1500", "uom": "metres", "unit_price": "45", "amount": "67500.00"},
        {"description": "M6 Hex Socket Bolts", "qty": "500", "uom": "boxes", "unit_price": "65", "amount": "32500.00"},
    ]
    iid, did = world["mk_stored_inv"](
        "SCAN-202612-001", pdf, lines, subtotal="100000.00", tax="0.00", total="100000.00",
        po_id=world["ids"]["po_gds"], tax_rate=None, ocr_text=None,
    )
    db = world["S"]()
    assert _open_types(db, iid) == set()

    summary1 = run_controls_recheck(db)

    inv = db.query(Invoice).filter_by(id=iid).first()
    doc = db.query(Document).filter_by(id=did).first()
    assert "incorrect_tax" in _open_types(db, iid)
    assert inv.status == "exception"
    assert inv.tax_rate is not None and Decimal(str(inv.tax_rate)) == Decimal("0.06")
    assert "6%" in (getattr(doc, "ocr_text", None) or ""), f"OCR text not persisted on Document: {getattr(doc, 'ocr_text', None)!r}"
    det1 = [d for d in summary1["details"] if d["invoice_id"] == str(iid)][0]
    assert det1.get("text_source") not in ("text_layer", "saved_ocr_text", "unavailable")
    open_exc = db.query(ExceptionRecord).filter_by(invoice_id=iid, type="incorrect_tax").filter(ExceptionRecord.status.notin_(("resolved", "rejected"))).first()
    assert "6" in open_exc.reason and "0.00" in open_exc.reason

    # HTTP /approve must refuse with 400 naming incorrect_tax (admin limit is high enough to pass limit check)
    r = world["client"].post(f"/api/v1/invoices/{iid}/approve", json={}, headers=world["headers"])
    assert r.status_code == 400, f"Expected 400 on approve, got {r.status_code}: {r.text}"
    assert "incorrect_tax" in r.text
    db.expire_all()
    assert db.query(Invoice.status).filter_by(id=iid).scalar() == "exception"

    # Second re-check reuses saved OCR text and stays idempotent (still exactly 1 open incorrect_tax)
    summary2 = run_controls_recheck(db)
    open_tax_rows = db.query(ExceptionRecord).filter_by(invoice_id=iid, type="incorrect_tax").filter(ExceptionRecord.status.notin_(("resolved", "rejected"))).all()
    assert len(open_tax_rows) == 1
    det2 = [d for d in summary2["details"] if d["invoice_id"] == str(iid)][0]
    assert det2.get("text_source") == "saved_ocr_text"
    db.close()


def test_ingestion_stores_printed_tax_rate_field_and_document_text(world):
    db = world["S"]()
    pdf = _pdf_bytes([
        "Tax Parts Sdn Bhd  SST No: W10-1808-55555555", "TAX INVOICE", "Invoice No: RT-ING-OK",
        "Date: 2026-12-23", "Due Date: 2027-01-22", "PO No: PO-RT-SVC",
        "Maintenance Service 10 hours 100.00 1000.00",
        "Subtotal: RM 1000.00", "SST 6%: RM 60.00", "Total: RM 1060.00",
    ])
    doc = save_uploaded_file(db, world["ids"]["org_id"], "rt_ing_ok.pdf", "application/pdf", pdf)
    inv = create_invoice_from_document(db=db, org_id=world["ids"]["org_id"], document_id=doc.id, use_llm_fallback=False)

    db.refresh(doc)
    trf = _latest_tax_rate_field(db, inv.id)
    assert trf is not None, "tax_rate InvoiceField missing after ingestion"
    assert Decimal(str(trf.value)) == Decimal("0.06")
    assert (getattr(doc, "ocr_text", None) or "").find("SST 6%") >= 0, f"Document text not saved on ingestion: {getattr(doc, 'ocr_text', None)!r}"
    db.close()
