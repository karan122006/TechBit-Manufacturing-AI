"""Item 4 tests — one-off controls re-check script & PO quantity reversion.

  - Re-runs supplier, tax, duplicate and gate checks on every invoice not yet paid or rejected.
  - Never modifies paid or rejected invoices (status or exceptions).
  - Reverts failing invoices' PO quantities (qty_invoiced_cumulative excludes failing invoices).
  - Script backs up DB FIRST (backup verified & contains pre-change state) before modifying target DB.
"""
import json
import subprocess
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.recheck_controls import run_controls_recheck


def _build_world(db_file: Path):
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = S()

    from app.models.org import Organization
    org = Organization(slug=f"re-{uuid4().hex[:6]}", name="Recheck Org")
    db.add(org)
    db.flush()
    sup = Supplier(org_id=org.id, display_name="Recheck Supplier Sdn Bhd", sst_number="W10-1808-10000009", is_active=True)
    db.add(sup)
    db.flush()

    po = PurchaseOrder(org_id=org.id, supplier_id=sup.id, po_number="PO-RE-100", status="issued", ordered_at=date(2026, 10, 1), payment_terms="Net 30", currency="MYR", total_amount=Decimal("10000"))
    db.add(po)
    db.flush()
    pl = PurchaseOrderLine(
        po_id=po.id, line_no=1, description="Industrial Bolt M10", sku="BLT-M10",
        qty_ordered=Decimal("200"), uom="pieces", unit_price=Decimal("10"), amount=Decimal("2000"),
        qty_received_cumulative=Decimal("200"), qty_accepted_cumulative=Decimal("200"), qty_rejected_cumulative=Decimal("0"),
        qty_invoiced_cumulative=Decimal("120"),  # deliberately stale/inflated cached qty
    )
    db.add(pl)
    db.flush()
    grn = GoodsReceipt(org_id=org.id, po_id=po.id, grn_number="GRN-RE-100", received_at=datetime(2026, 10, 3, 10, 0))
    db.add(grn)
    db.flush()
    gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=pl.id, qty_received=Decimal("200"), uom="pieces")
    db.add(gl)
    db.flush()
    db.add(QualityInspection(grn_line_id=gl.id, qty_inspected=Decimal("200"), qty_accepted=Decimal("200"), qty_rejected=Decimal("0"), qty_pending=Decimal("0"), inspection_date=date(2026, 10, 3)))

    doc = Document(org_id=org.id, channel="upload", storage_path="/tmp/re.pdf", sha256=uuid4().hex, mime="application/pdf", received_at=datetime(2026, 10, 5))
    db.add(doc)
    db.flush()

    def mk_inv(num, qty, status, tax=Decimal("0"), tax_rate=None, total=None):
        t = Decimal(str(total)) if total is not None else (Decimal(str(qty)) * Decimal("10") + tax)
        sub = Decimal(str(qty)) * Decimal("10")
        inv = Invoice(
            org_id=org.id, document_id=doc.id, supplier_id=sup.id, po_id=po.id,
            invoice_number=num, invoice_number_norm=num.replace("-", ""), invoice_date=date(2026, 10, 5),
            due_date=date(2026, 11, 4), payment_terms="Net 30", currency="MYR",
            subtotal=sub, tax=tax, tax_rate=tax_rate, total=t, status=status,
        )
        db.add(inv)
        db.flush()
        db.add(InvoiceLine(invoice_id=inv.id, line_no=1, description="Industrial Bolt M10", sku="BLT-M10", qty=Decimal(str(qty)), uom="pieces", unit_price=Decimal("10"), amount=sub, po_line_id=pl.id))
        # Add clean extracted fields so gate core-field presence checks have records
        flds = {
            "invoice_number": num, "supplier_name": "Recheck Supplier Sdn Bhd", "invoice_date": "2026-10-05",
            "due_date": "2026-11-04", "po_number": "PO-RE-100", "subtotal": str(sub), "tax": str(tax), "total": str(t),
        }
        for fn, fv in flds.items():
            db.add(__import__("app.models.invoice", fromlist=["InvoiceField"]).InvoiceField(
                invoice_id=inv.id, field=fn, value=fv, confidence=Decimal("0.990"), raw_confidence=Decimal("0.99"),
                source="human" if fn == "invoice_number" else "pdf_text", version=1, validation_status="validated",
            ))
        return inv

    inv_paid = mk_inv("INV-RE-PAID", 10, "paid")  # not touched (status paid)
    inv_rej = mk_inv("INV-RE-REJ", 10, "rejected")  # not touched (status rejected)
    # Paid invoice acts as original for duplicate (inv_dup copies its invoice number)
    inv_paid_dup_source = mk_inv("INV-RE-ORIG", 10, "paid")
    inv_bad_tax = mk_inv("INV-RE-BADTAX", 30, "awaiting_approval", tax=Decimal("10"), tax_rate=Decimal("0.10"))  # 10% printed expects 30, tax is 10!
    inv_dup = mk_inv("INV-RE-ORIG", 20, "awaiting_approval")  # duplicate invoice number of paid original
    inv_clean = mk_inv("INV-RE-CLEAN", 25, "awaiting_approval")

    db.commit()
    out_ids = {
        "org_id": org.id, "po_id": po.id, "pl_id": pl.id,
        "paid_id": inv_paid.id, "rej_id": inv_rej.id, "paid_dup_src_id": inv_paid_dup_source.id,
        "bad_tax_id": inv_bad_tax.id, "dup_id": inv_dup.id, "clean_id": inv_clean.id,
    }
    db.close()
    return engine, S, out_ids


def test_recheck_skips_paid_rejected_and_reverts_po_quantities(tmp_path):
    db_file = tmp_path / "re.db"
    engine, S, ids = _build_world(db_file)
    db = S()

    def open_types(iid):
        return {r.type for r in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == iid, ExceptionRecord.status.notin_(("resolved", "rejected"))).all()}

    paid_exc_before = open_types(ids["paid_id"])
    rej_exc_before = open_types(ids["rej_id"])

    summary = run_controls_recheck(db, actor_id=None)

    # Paid and rejected invoices completely untouched (no new exceptions, status unchanged)
    assert db.query(Invoice.status).filter(Invoice.id == ids["paid_id"]).scalar() == "paid"
    assert db.query(Invoice.status).filter(Invoice.id == ids["rej_id"]).scalar() == "rejected"
    assert open_types(ids["paid_id"]) == paid_exc_before
    assert open_types(ids["rej_id"]) == rej_exc_before

    # Bad tax invoice -> incorrect_tax open, status exception
    assert "incorrect_tax" in open_types(ids["bad_tax_id"])
    assert db.query(Invoice.status).filter(Invoice.id == ids["bad_tax_id"]).scalar() == "exception"

    # Duplicate invoice -> duplicate_invoice open, status exception
    assert "duplicate_invoice" in open_types(ids["dup_id"])
    assert db.query(Invoice.status).filter(Invoice.id == ids["dup_id"]).scalar() == "exception"

    # Clean invoice unchanged
    assert db.query(Invoice.status).filter(Invoice.id == ids["clean_id"]).scalar() == "awaiting_approval"

    # PO line qty_invoiced_cumulative reverted: ONLY non-failing non-rejected invoiced qty counts
    # paid invoices (10 + 10 = 20) + clean (25) = 45; failing 30 and duplicate 20 and rejected 10 excluded
    pl = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.id == ids["pl_id"]).first()
    got_inv = Decimal(str(pl.qty_invoiced_cumulative)).quantize(Decimal("0.01"))
    assert got_inv == Decimal("45.00"), f"Expected reverted invoiced qty 45.00, got {got_inv}"

    # Summary reports what changed
    assert summary["scanned_count"] == 3  # 6 invoices total minus 2 paid and 1 rejected = 3 non-paid/rejected
    assert len(summary["po_quantity_changes"]) >= 1
    db.close()
    engine.dispose()


def test_recheck_script_backs_up_before_writing(tmp_path):
    db_file = tmp_path / "case.db"
    engine, S, ids = _build_world(db_file)
    engine.dispose()

    report_path = tmp_path / "report.json"
    script = Path(__file__).resolve().parent.parent / "scripts" / "recheck_invoice_controls.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--db", str(db_file), "--report", str(report_path)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, f"Script failed:\n{proc.stdout}\n{proc.stderr}"

    backups = list((tmp_path / "backups").glob("*_pre_recheck_*.db"))
    assert backups, f"No backup file created before running script in {tmp_path}/backups"

    # Backup DB must hold PRE-change state (bad_tax invoice still awaiting_approval, old qty 120)
    import sqlite3
    bconn = sqlite3.connect(str(backups[0]))
    b_status = bconn.execute("SELECT status FROM invoices WHERE id = ?", (str(ids["bad_tax_id"]).replace("-", ""),)).fetchone()
    # UUID storage format may be hex without dashes — match via invoice_number instead
    b_status = bconn.execute("SELECT status FROM invoices WHERE invoice_number = 'INV-RE-BADTAX'").fetchone()[0]
    assert b_status == "awaiting_approval", f"Backup taken AFTER changes, not before: {b_status}"
    bconn.close()

    # Live target DB changed and report JSON written
    tconn = sqlite3.connect(str(db_file))
    t_status = tconn.execute("SELECT status FROM invoices WHERE invoice_number = 'INV-RE-BADTAX'").fetchone()[0]
    assert t_status == "exception"
    tconn.close()

    rep = json.loads(report_path.read_text(encoding="utf-8"))
    assert rep["failed_count"] >= 2


def test_recheck_db_created_invoice_without_invoicefield_rows_uses_columns(tmp_path):
    """Invoices created directly in DB (columns set, no InvoiceField extraction metadata) must not fail gate on 'missing subtotal'."""
    db_file = tmp_path / "re2.db"
    engine, S, ids = _build_world(db_file)
    db = S()
    # inv_clean had InvoiceField rows added by helper — delete them so it looks like a DB-created invoice
    from app.models.invoice import InvoiceField
    db.query(InvoiceField).filter(InvoiceField.invoice_id == ids["clean_id"]).delete(synchronize_session=False)
    db.commit()

    summary = run_controls_recheck(db, actor_id=None)

    assert db.query(Invoice.status).filter(Invoice.id == ids["clean_id"]).scalar() == "awaiting_approval"
    clean_detail = [d for d in summary["details"] if d["invoice_id"] == str(ids["clean_id"])][0]
    assert clean_detail["failed"] is False, f"DB-created clean invoice falsely failed re-check: {clean_detail}"
    assert "extraction_uncertainty" not in clean_detail["open_exceptions"]
    db.close()
    engine.dispose()
