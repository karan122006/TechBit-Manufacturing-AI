"""Demo data must carry correct Malaysian sales tax (10% / some 5%) with matching printed label,
keep deliberate problem cases + exactly one wrong-tax invoice, and survive re-check cleanly."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.demo_data import build_demo_pdf_bytes, generate_demo_data
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services import documents as docs_svc
from app.services.document_blocks import read_digital_pdf_blocks
from app.services.recheck_controls import run_controls_recheck
from app.services.tax_validation import extract_printed_tax_rate


def _pct_str(rate: Decimal) -> str:
    return f"{(rate * Decimal('100')).quantize(Decimal('0.01')).normalize():f}"


def _rm(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_demo_pdf_label_matches_tax_amount_not_hardcoded_6pct(tmp_path):
    lines = [("Brake Pad Set Front", Decimal("1000"), "pieces", Decimal("60.50"), Decimal("60500.00"))]
    pdf_bytes = build_demo_pdf_bytes(
        "Berjaya Precision Parts Sdn Bhd", "INV-LBL-10", "PO-LBL-1", "2026-12-01",
        lines, "60,500.00", "6,050.00", "66,550.00",
    )
    p10 = tmp_path / "lbl10.pdf"
    p10.write_bytes(pdf_bytes)
    t10 = read_digital_pdf_blocks(str(p10)).full_text
    assert "SST 10%" in t10, f"Expected SST 10% label in PDF text:\n{t10}"
    assert "SST 6%" not in t10
    assert "6,050.00" in t10
    assert extract_printed_tax_rate(t10) == Decimal("0.10")

    pdf5 = build_demo_pdf_bytes(
        "Berjaya Precision Parts Sdn Bhd", "INV-LBL-5", "PO-LBL-1", "2026-12-01",
        lines, "60,500.00", "3,025.00", "63,525.00",
    )
    p5 = tmp_path / "lbl5.pdf"
    p5.write_bytes(pdf5)
    t5 = read_digital_pdf_blocks(str(p5)).full_text
    assert "SST 5%" in t5, f"Expected SST 5% label in PDF text:\n{t5}"
    assert extract_printed_tax_rate(t5) == Decimal("0.05")


def _seed_other_org(db):
    org = Organization(slug="precision-auto", name="Precision Auto Components", currency="MYR", is_active=True)
    db.add(org)
    db.flush()
    sup = Supplier(org_id=org.id, display_name="Precision Supplier Sdn Bhd", sst_number="W10-1808-99998888", is_active=True)
    db.add(sup)
    db.flush()
    po = PurchaseOrder(org_id=org.id, supplier_id=sup.id, po_number="PO-PA-001", status="issued", ordered_at=date(2026, 11, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("1000.00"))
    db.add(po)
    db.flush()
    doc = Document(org_id=org.id, channel="upload", storage_path="/tmp/pa.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime(2026, 11, 2, 9, 0))
    db.add(doc)
    db.flush()
    inv = Invoice(
        org_id=org.id, document_id=doc.id, supplier_id=sup.id, po_id=po.id,
        invoice_number="PA-INV-1", invoice_number_norm="PAINV1", invoice_date=date(2026, 11, 2),
        due_date=date(2026, 12, 2), payment_terms="Net 30", currency="MYR",
        subtotal=Decimal("1000.00"), tax=Decimal("100.00"), tax_rate=Decimal("0.10"), total=Decimal("1100.00"), status="approved",
    )
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="Widget", qty=Decimal("10"), uom="pieces", unit_price=Decimal("100"), amount=Decimal("1000.00")))
    db.commit()
    return org.id, inv.id


def _org_rows_snapshot(db, org_id):
    invs = sorted(
        [(str(i.id), i.invoice_number, i.status, str(i.subtotal), str(i.tax), str(i.total), str(i.tax_rate), str(i.supplier_id), str(i.po_id))
         for i in db.query(Invoice).filter(Invoice.org_id == org_id).all()],
        key=lambda x: x[0],
    )
    pos = sorted([(str(p.id), p.po_number, p.status, str(p.total_amount)) for p in db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id).all()])
    sups = sorted([(str(s.id), s.display_name, s.sst_number) for s in db.query(Supplier).filter(Supplier.org_id == org_id).all()])
    excs = sorted([(str(e.id), str(e.invoice_id), e.type, e.status) for e in db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id).all()])
    return {"invoices": invs, "pos": pos, "suppliers": sups, "exceptions": excs}


def test_demo_regeneration_and_recheck_produce_clean_tax_and_only_deliberate_exceptions(tmp_path, monkeypatch):
    def _fake_uploads(org_id):
        d = tmp_path / "uploads" / str(org_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(docs_svc, "get_uploads_dir", _fake_uploads)

    engine = create_engine(f"sqlite:///{tmp_path / 'demo.db'}", connect_args={"check_same_thread": False})
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = S()

    other_org_id, _ = _seed_other_org(db)
    other_before = _org_rows_snapshot(db, other_org_id)

    generate_demo_data(db, force=False)
    run_controls_recheck(db)

    # Regenerate ONLY perdana-demo via --force path and re-run controls re-check (same flow as live run)
    generate_demo_data(db, force=True)
    run_controls_recheck(db)

    # precision-auto untouched after both initial generation and --force regeneration + re-checks
    assert _org_rows_snapshot(db, other_org_id) == other_before, "Other org (precision-auto) data changed!"

    demo_org = db.query(Organization).filter_by(slug="perdana-demo").first()
    invs = db.query(Invoice).filter(Invoice.org_id == demo_org.id).all()
    assert len(invs) == 20, f"Expected 20 demo invoices, got {len(invs)}"

    status_counts = {}
    for inv in invs:
        status_counts[inv.status] = status_counts.get(inv.status, 0) + 1
    assert status_counts.get("paid", 0) == 5, f"status counts: {status_counts}"
    assert status_counts.get("approved", 0) == 5, f"status counts: {status_counts}"
    assert status_counts.get("awaiting_approval", 0) == 4, f"status counts: {status_counts}"
    assert status_counts.get("exception", 0) == 6, f"status counts: {status_counts}"
    assert sum(status_counts.values()) == 20

    open_ex_by_inv = {}
    for e in db.query(ExceptionRecord).filter(ExceptionRecord.org_id == demo_org.id, ExceptionRecord.status.notin_(("resolved", "rejected"))).all():
        open_ex_by_inv.setdefault(e.invoice_id, []).append(e)

    ex_invs = [i for i in invs if i.status == "exception"]
    assert {i.id for i in ex_invs} == set(open_ex_by_inv.keys()), "Open exceptions exist on non-exception invoices or exception invoices lack open exceptions!"

    # Deliberate problem groups: 2 price, 2 qty, 1 duplicate, 1 incorrect_tax (disjoint sets covering all 6)
    price_ids = {i.id for i in ex_invs if any(e.type == "price_mismatch" for e in open_ex_by_inv.get(i.id, []))}
    qty_ids = {i.id for i in ex_invs if any(e.type == "qty_mismatch" for e in open_ex_by_inv.get(i.id, []))}
    dup_ids = {i.id for i in ex_invs if any(e.type == "duplicate_invoice" for e in open_ex_by_inv.get(i.id, []))}
    tax_ids = {i.id for i in ex_invs if any(e.type == "incorrect_tax" for e in open_ex_by_inv.get(i.id, []))}
    assert len(price_ids) == 2
    assert len(qty_ids) == 2
    assert len(dup_ids) == 1
    assert len(tax_ids) == 1, f"Expected exactly 1 wrong-tax invoice, got {len(tax_ids)}"
    assert price_ids | qty_ids | dup_ids | tax_ids == {i.id for i in ex_invs}
    assert len(price_ids & qty_ids) == 0 and len(tax_ids & (price_ids | qty_ids | dup_ids)) == 0

    # Wrong-tax invoice has ONLY incorrect_tax open
    wrong_tax_inv = [i for i in ex_invs if i.id in tax_ids][0]
    assert {e.type for e in open_ex_by_inv[wrong_tax_inv.id]} == {"incorrect_tax"}

    # Clean invoices: correct 10% or 5% tax, total = subtotal + tax, PDF label matches
    clean_invs = [i for i in invs if i.status != "exception"]
    assert len(clean_invs) == 14
    seen_rates = set()
    for inv in clean_invs:
        sub = Decimal(str(inv.subtotal))
        tax = Decimal(str(inv.tax))
        tot = Decimal(str(inv.total))
        rate = Decimal(str(inv.tax_rate)) if inv.tax_rate is not None else None
        assert rate in (Decimal("0.05"), Decimal("0.10")), f"{inv.invoice_number} bad tax_rate {rate}"
        assert tax == _rm(sub * rate), f"{inv.invoice_number} tax {tax} != subtotal*rate {_rm(sub * rate)}"
        assert tot == sub + tax, f"{inv.invoice_number} total {tot} != sub + tax {sub + tax}"
        seen_rates.add(rate)

        doc = db.query(Document).filter_by(id=inv.document_id).first()
        text = doc.ocr_text or read_digital_pdf_blocks(doc.storage_path).full_text
        assert f"SST {_pct_str(rate)}%" in text, f"{inv.invoice_number} PDF label mismatch: {text}"
        assert f"RM {tax:,.2f}" in text, f"{inv.invoice_number} PDF tax amount text mismatch ({tax}): {text}"
        assert extract_printed_tax_rate(text) == rate

    assert seen_rates == {Decimal("0.05"), Decimal("0.10")}, f"Both 10% and 5% rates should be represented: {seen_rates}"

    db.close()
    engine.dispose()
