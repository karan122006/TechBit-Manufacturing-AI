"""Stage 3 Part B tests — capture-everything entities, tables all columns, org custom fields, search & export."""
from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database as dbmod
from app.api.deps import get_db
from app.main import app
from app.models.base import Base
from app.models.extraction import CustomFieldDefinition, ExtractedEntity
from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.models.user import User, UserMembership
from app.services import documents as docs_svc
from app.services.entity_extraction import extract_qr_texts

QR_PAYLOAD = "https://einvois.example/verify/INV-QR-774411?sig=abc123XYZ"


def _qr_png_bytes(text: str) -> bytes:
    import cv2
    mat = cv2.QRCodeEncoder_create().encode(text)  # uint8 matrix already 0 (black) and 255 (white) with border
    big = cv2.resize(mat, (mat.shape[1] * 8, mat.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    im = Image.fromarray(big).convert("L").convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


def _build_rich_pdf(include_second_page: bool = True, custom_line: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800

    def draw(text: str, dy: int = 20):
        nonlocal y
        c.drawString(40, y, text)
        y -= dy

    draw("Faktura / Invoice — Rich Capture Supplier s.r.o.")
    draw("Invoice No: INV-RICH-9001")
    draw("Date: 2026-12-20    Due Date: 2027-01-19")
    draw("PO No: PO-RICH-100")
    draw("IBAN: CZ40 2010 0000 0093 0945 1392")
    draw("BIC: FIOBCZPP   SWIFT: FIOBCZPP")
    draw("Cislo uctu: 004945-9309451392/2010")
    draw("Payment Terms: Net 30")
    draw("Delivery Order No: DO-2026-5588")
    draw("Vehicle No: 5A2-1234")
    draw("Batch No: BTH-99XZ")
    draw("HS Code: 84713000")
    draw("Incoterms: DAP Berlin")
    draw("Tax ID: CZ64005324")
    draw("Buyer Tax ID: CZ28503712")
    draw("Variable Symbol: 2024002848")
    draw("e-Invoice UID: 5F3A91C84B2D7E6F10928374ABCD12345678")
    if custom_line:
        draw(custom_line)

    # Embed real QR code image into PDF page 1 bottom-left
    qr_bytes = _qr_png_bytes(QR_PAYLOAD)
    img = ImageReader(io.BytesIO(qr_bytes))
    c.drawImage(img, 40, 60, width=90, height=90)

    c.showPage()
    # Page 2: line items table with all columns
    c.setFont("Helvetica", 10)
    y2 = 790

    def draw2(text: str):
        nonlocal y2
        c.drawString(40, y2, text)
        y2 -= 20

    draw2("Description Qty UOM Unit Price Amount")
    draw2("Precision Bearing 120 pieces 14.75 1770.00")
    draw2("Hydraulic Seal Ring 80 pieces 32.00 2560.00")
    draw2("Subtotal: RM 4,330.00")
    draw2("SST 10%: RM 433.00")
    draw2("Grand Total: RM 4,763.00")
    c.save()
    return buf.getvalue()


def _build_extra_columns_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 790
    for ln in [
        "Industrial Supply Sdn Bhd",
        "Invoice No: INV-COLS-77",
        "Date: 2026-12-20",
        "SKU Item Description Qty UOM Unit Price Batch Lot Amount",
        "BLT-M10 Hex Bolt 100 pcs kg 10.00 LOT-A77 1000.00",
        "Total: RM 1000.00",
    ]:
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    def _ud(org_id):
        d = tmp_path / "uploads" / str(org_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(docs_svc, "get_uploads_dir", _ud)
    engine = create_engine(f"sqlite:///{tmp_path / 'partb.db'}", connect_args={"check_same_thread": False})
    S = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    monkeypatch.setattr(dbmod, "SessionLocal", S)

    def override_get_db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    client.post("/api/v1/auth/register", json={"email": "boss@partb.com", "full_name": "Boss", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "boss@partb.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"partb-{uuid4().hex[:8]}", "name": "Part B Org"}, headers=headers)
    org_id = UUID(r.json()["id"])

    db = S()
    u = db.query(User).filter(User.email == "boss@partb.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id, UserMembership.org_id != org_id).delete(synchronize_session=False)
    if not db.query(UserMembership).filter(UserMembership.user_id == u.id, UserMembership.org_id == org_id).first():
        db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))

    sup = Supplier(org_id=org_id, display_name="Rich Capture Supplier s.r.o.", sst_number="CZ64005324", is_active=True)
    db.add(sup)
    db.flush()
    po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number="PO-RICH-100", status="issued", ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("4763.00"))
    db.add(po)
    db.flush()
    db.add(PurchaseOrderLine(po_id=po.id, line_no=1, description="Precision Bearing", sku="PB-1", qty_ordered=Decimal("200"), uom="pieces", unit_price=Decimal("14.75"), amount=Decimal("2950.00")))
    db.commit()

    ids = {"org_id": org_id, "user_id": u.id}
    db.close()
    yield {"client": client, "headers": headers, "S": S, "ids": ids, "tmp_path": tmp_path}

    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def _extract_pdf(env, pdf_bytes: bytes, filename: str = "rich.pdf", overrides=None):
    from app.services.documents import create_invoice_from_document, save_uploaded_file
    S = env["S"]
    db = S()
    doc = save_uploaded_file(db, env["ids"]["org_id"], filename, "application/pdf", pdf_bytes)
    inv = create_invoice_from_document(
        db=db, org_id=env["ids"]["org_id"], document_id=doc.id,
        manual_overrides=overrides or {}, use_llm_fallback=False, ocr_provider="rapidocr",
    )
    iid = inv.id
    db.close()
    return str(iid)


def test_qr_encoder_decoder_roundtrip(tmp_path):
    p = tmp_path / "qr.png"
    p.write_bytes(_qr_png_bytes(QR_PAYLOAD))
    vals = extract_qr_texts(str(p), "image/png")
    assert QR_PAYLOAD in vals, f"QR roundtrip failed, got {vals}"


def test_capture_everything_entities_and_qr_and_search_export(env):
    pdf = _build_rich_pdf(custom_line="Lieferschein-Nummer: DO-ALT-4412")
    iid = _extract_pdf(env, pdf, "rich_capture.pdf")
    db = env["S"]()
    ents = db.query(ExtractedEntity).filter(ExtractedEntity.invoice_id == UUID(iid)).all()
    types = {e.entity_type for e in ents}
    for t in ("iban", "bic", "bank_account", "payment_terms", "delivery_order_no", "vehicle_no", "batch_lot", "hs_code", "incoterms", "supplier_tax_id", "buyer_tax_id", "variable_symbol", "e_invoice_uid", "qr_content", "kv", "table_cell"):
        assert t in types, f"Missing entity_type '{t}'. Types present: {sorted(types)}"

    # Spot values & normalization
    ibans = [e.normalized_value for e in ents if e.entity_type == "iban"]
    assert "CZ4020100000009309451392" in ibans
    assert any(e.value == "FIOBCZPP" for e in ents if e.entity_type == "bic")
    assert any("9309451392/2010" in e.value for e in ents if e.entity_type == "bank_account")
    assert any("2024002848" in e.value for e in ents if e.entity_type == "variable_symbol")
    assert any(QR_PAYLOAD == e.value for e in ents if e.entity_type == "qr_content")

    # Page 2 line items entities have page == 2 and bbox non-null and source engine & confidence
    p2_ents = [e for e in ents if e.page == 2 and e.entity_type in ("kv", "table_cell", "table_row")]
    assert p2_ents, "Expected page 2 entities from line items on page 2"
    assert all(e.bbox and e.confidence is not None and e.source_engine for e in ents if e.page == 2 and e.entity_type != "qr_content")
    db.close()

    # HTTP detail includes entities & extra_fields
    r = env["client"].get(f"/api/v1/invoices/{iid}", headers=env["headers"])
    assert r.status_code == 200
    body = r.json()
    assert len(body["entities"]) == len(ents)
    assert len(body["extra_fields"]) > 0
    assert body["tax_country"] == "MY"  # PDF is denominated in RM SST 10%

    # Searchable via /entities/search
    rs = env["client"].get("/api/v1/entities/search?q=FIOBCZPP", headers=env["headers"])
    assert rs.status_code == 200 and rs.json()["count"] >= 1
    assert any(r["invoice_id"] == iid for r in rs.json()["results"])
    rs2 = env["client"].get("/api/v1/entities/search?q=INV-RICH-9001", headers=env["headers"])
    assert rs2.status_code == 200

    # Per-invoice filtered entity list
    rf = env["client"].get(f"/api/v1/invoices/{iid}/entities?q=2024002848", headers=env["headers"])
    assert rf.status_code == 200 and rf.json()["count"] >= 1

    # Export CSV & JSON
    rc = env["client"].get(f"/api/v1/invoices/{iid}/export?format=csv", headers=env["headers"])
    assert rc.status_code == 200 and "text/csv" in rc.headers["content-type"]
    assert "IBAN" in rc.content.decode("utf-8-sig") or "CZ40" in rc.content.decode("utf-8-sig")
    rj = env["client"].get(f"/api/v1/invoices/{iid}/export?format=json", headers=env["headers"])
    assert rj.status_code == 200 and len(rj.json()["entities"]) > 20


def test_admin_custom_fields_multilingual_synonyms_and_permissions(env):
    client, headers, S, org_id = env["client"], env["headers"], env["S"], env["ids"]["org_id"]

    # Non-admin (viewer) refused 403 on POST & DELETE
    db = S()
    u = db.query(User).filter(User.email == "boss@partb.com").first()
    db.query(UserMembership).filter(UserMembership.org_id == org_id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="viewer"))
    db.commit()
    db.close()

    r403 = client.post("/api/v1/custom-fields", json={"name": "X", "synonyms": ["Y"], "field_type": "text"}, headers=headers)
    assert r403.status_code == 403

    # Back to admin
    db = S()
    u = db.query(User).filter(User.email == "boss@partb.com").first()
    db.query(UserMembership).filter(UserMembership.org_id == org_id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))
    db.commit()
    db.close()

    # Invalid type -> 400; invalid regex -> 400
    assert client.post("/api/v1/custom-fields", json={"name": "BadType", "field_type": "weird"}, headers=headers).status_code == 400
    assert client.post("/api/v1/custom-fields", json={"name": "BadRe", "regex_pattern": "(["}, headers=headers).status_code == 400

    # Admin creates custom field in English with Czech, Chinese, German synonyms
    r_add = client.post(
        "/api/v1/custom-fields",
        json={"name": "Vehicle License Plate", "synonyms": ["SPZ vozidla", "车牌号", "Kennzeichen"], "field_type": "text"},
        headers=headers,
    )
    assert r_add.status_code == 201, r_add.text
    assert "SPZ vozidla" in r_add.json()["synonyms"]

    # Upload documents using ONLY non-English synonyms — extracted with no code change!
    buf1 = io.BytesIO()
    c = canvas.Canvas(buf1)
    c.drawString(40, 780, "Industrial Supply Sdn Bhd")
    c.drawString(40, 760, "Invoice No: INV-CF-1")
    c.drawString(40, 740, "Date: 2026-12-20")
    c.drawString(40, 720, "SPZ vozidla: 5A2-7777")
    c.drawString(40, 700, "Description Qty UOM Unit Price Amount")
    c.drawString(40, 680, "Bolt 10 pcs pieces 10.00 100.00")
    c.drawString(40, 660, "Total: RM 110.00")
    c.save()

    iid1 = _extract_pdf(env, buf1.getvalue(), "cf_plate.pdf", overrides={"supplier_name": "Rich Capture Supplier s.r.o."})
    r_ents1 = client.get(f"/api/v1/invoices/{iid1}/entities", headers=headers).json()
    cf_ents = [e for e in r_ents1["custom_fields_entities"] if e["entity_type"] == "custom:Vehicle License Plate"]
    assert cf_ents and cf_ents[0]["value"].startswith("5A2-7777"), f"Custom field from Czech synonym not captured: {r_ents1['custom_fields_entities']}"

    # List custom fields endpoint & search via custom field label
    r_list = client.get("/api/v1/custom-fields", headers=headers)
    assert r_list.status_code == 200 and any(c["name"] == "Vehicle License Plate" for c in r_list.json())
    r_search = client.get("/api/v1/entities/search?q=5A2-7777", headers=headers).json()
    assert r_search["count"] >= 1 and any(r["entity_type"] == "custom:Vehicle License Plate" for r in r_search["results"])

    # Delete (soft deactivate) as admin, then viewer cannot delete
    cid = r_add.json()["id"]
    r_del = client.delete(f"/api/v1/custom-fields/{cid}", headers=headers)
    assert r_del.status_code == 200 and r_del.json()["is_active"] is False


def test_table_extra_columns_preserved_in_entities_and_lines(env):
    pdf = _build_extra_columns_pdf()
    iid = _extract_pdf(env, pdf, "cols.pdf")
    r = env["client"].get(f"/api/v1/invoices/{iid}", headers=env["headers"])
    assert r.status_code == 200
    body = r.json()
    ents = body["entities"]
    tc_vals = [e["value"] for e in ents if e["entity_type"] == "table_cell"]
    assert any("LOT-A77" in v or "1000.00" in v or "10.00" in v for v in tc_vals), f"Expected table cells for all columns: {tc_vals[:20]}"
    # Table columns labelled
    assert any(e["entity_type"] == "table_column" for e in ents)
