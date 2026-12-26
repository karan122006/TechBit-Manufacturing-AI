"""Demo data generator — one Malaysian manufacturer, 20 suppliers, 3 months of records.

Creates a SEPARATE demo organisation (slug='perdana-demo') and user demo@perdana.com / demo123.
Never deletes or modifies existing organisations or data in techbit.db.

Run:
    python -m app.demo_data            # idempotent: skips if perdana-demo already exists
    python -m app.demo_data --force    # regenerate ONLY the perdana-demo org's records
"""
from __future__ import annotations

import io
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from sqlalchemy.orm import Session

from app.database import SessionLocal, init_db
from app.models.audit import AuditLog
from app.models.exceptions import Approval, ExceptionAction, ExceptionRecord
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.matching import MatchLineResult, MatchResult
from app.models.org import Organization
from app.models.payment import PaymentRecord, TolerancePolicy
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.models.user import User, UserMembership
from app.services.auth import get_password_hash
from app.services.documents import (
    create_invoice_from_document, normalize_invoice_number, save_uploaded_file,
)
from app.services.matching import generate_exceptions_from_match, match_invoice

DEMO_SLUG = "perdana-demo"
DEMO_EMAIL = "demo@perdana.com"
DEMO_PASSWORD = "demo123"

SUPPLIER_NAMES = [
    "Berjaya Precision Parts Sdn Bhd", "Selangor Polymer Industries Sdn Bhd",
    "Sinar Elektronik Sdn Bhd", "Mega Metal Fabrication Sdn Bhd",
    "Penang Industrial Supplies Sdn Bhd", "Klang Valley Hardware Sdn Bhd",
    "Nusantara Rubber Products Sdn Bhd", "Perak Alloy Casting Sdn Bhd",
    "Sri Muda Packaging Industries Sdn Bhd", "Johor Fasteners Manufacturing Sdn Bhd",
    "Kemaman Marine Supplies Sdn Bhd", "Cyberjaya Components Sdn Bhd",
    "Ipoh Spring Industries Sdn Bhd", "Seremban Tooling Sdn Bhd",
    "Kuantan Industrial Plastics Sdn Bhd", "Alor Setar Metalworks Sdn Bhd",
    "Shah Alam Coatings Sdn Bhd", "Butterworth Electronic Supply Sdn Bhd",
    "Malacca Precision Engineering Sdn Bhd", "Kota Kinabalu Industrial Parts Sdn Bhd",
]

ITEM_CATALOG = [
    ("Brake Pad Set Front", "BP-F201", "pieces", Decimal("28.50")),
    ("M6 Hex Socket Bolts", "BOLT-M6", "boxes", Decimal("65.00")),
    ("Ball Bearing 6204-2RS", "BRG-6204", "pieces", Decimal("14.75")),
    ("Aluminium Extrusion 6061", "AL-6061", "kg", Decimal("22.40")),
    ("Polypropylene Resin PP512", "PP-512", "kg", Decimal("8.60")),
    ("Silicone Sealant Grey", "SIL-GRY", "litres", Decimal("32.00")),
    ("Hydraulic Hose 3/4 inch", "HH-34", "metres", Decimal("45.00")),
    ("Gearbox Shaft 45mm", "GB-S45", "pieces", Decimal("185.00")),
]


def rm(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def sales_tax_rate_for(po_idx: int) -> Decimal:
    """Deterministic sales tax mix on goods: mostly 10%, some 5% (never 6% service tax on goods)."""
    return Decimal("0.05") if po_idx % 4 == 1 else Decimal("0.10")


def build_demo_pdf_bytes(sup_name: str, inv_no: str, po_no: str, inv_date: str, lines: list, subtotal, tax, total, tax_rate=None, sst_number: str | None = None) -> bytes:
    """Render a realistic text PDF invoice via reportlab (BSD licence) with matching SST label."""
    from reportlab.pdfgen import canvas

    sub_d = Decimal(str(subtotal).replace(",", ""))
    tax_d = Decimal(str(tax).replace(",", ""))
    tot_d = Decimal(str(total).replace(",", ""))
    rate_d = Decimal(str(tax_rate)) if tax_rate is not None else ((tax_d / sub_d) if sub_d > 0 else Decimal("0"))
    pct = (rate_d * Decimal("100")).quantize(Decimal("0.01")).normalize()
    tax_label = f"SST {pct:f}%: RM {tax_d:,.2f}"

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, 795, sup_name)
    c.setFont("Helvetica", 9)
    sst_txt = f"SST No: {sst_number}" if sst_number else "SST No: W10-1808-87654321"
    c.drawString(40, 780, f"Lot 8, Jalan Perindustrian, Selangor  {sst_txt}")
    c.setFont("Helvetica-Bold", 15)
    c.drawRightString(550, 795, "TAX INVOICE")
    c.setFont("Helvetica", 10)
    c.drawRightString(550, 770, f"Invoice No: {inv_no}")
    c.drawRightString(550, 754, f"Date: {inv_date}")
    c.drawRightString(550, 738, f"Due Date: {(date.fromisoformat(inv_date) + timedelta(days=30)).isoformat()}")
    c.drawRightString(550, 722, f"PO No: {po_no}")

    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, 685, "Item / Description")
    c.drawRightString(330, 685, "Qty")
    c.drawString(345, 685, "UOM")
    c.drawRightString(445, 685, "Unit Price")
    c.drawRightString(550, 685, "Amount (RM)")

    y = 665
    c.setFont("Helvetica", 10)
    for desc, qty, uom, price, amt in lines:
        c.drawString(40, y, desc)
        c.drawRightString(330, y, str(qty))
        c.drawString(345, y, uom)
        c.drawRightString(445, y, f"{price}")
        c.drawRightString(550, y, f"{amt}")
        y -= 20

    c.drawRightString(550, y - 12, f"Subtotal: RM {sub_d:,.2f}")
    c.drawRightString(550, y - 30, tax_label)
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(550, y - 50, f"Grand Total: RM {tot_d:,.2f}")
    c.showPage()
    c.save()
    return buf.getvalue()


def build_scanned_pdf_bytes(pdf_bytes: bytes) -> bytes:
    """Convert PDF into a true image-only PDF (no text layer) via pypdfium2 + Pillow."""
    import tempfile
    import pypdfium2 as pdfium
    from PIL import ImageEnhance, ImageFilter

    with tempfile.TemporaryDirectory(dir=str(Path(__file__).resolve().parent)) as td:
        tp = Path(td) / "orig.pdf"
        tp.write_bytes(pdf_bytes)
        doc = pdfium.PdfDocument(str(tp))
        pil = doc[0].render(scale=140 / 72).to_pil().convert("RGB")
        doc.close()

    pil = ImageEnhance.Contrast(pil.filter(ImageFilter.GaussianBlur(radius=0.5))).enhance(0.94)
    out = io.BytesIO()
    pil.save(out, format="PDF", resolution=140.0)
    return out.getvalue()


def _purge_demo_org_records(db: Session, org_id) -> None:
    """Delete ONLY this org's transactional records (used only with explicit --force)."""
    invs = db.query(Invoice).filter(Invoice.org_id == org_id).all()
    inv_ids = [i.id for i in invs]
    for iid in inv_ids:
        db.query(InvoiceLine).filter(InvoiceLine.invoice_id == iid).delete(synchronize_session=False)
        db.query(InvoiceField).filter(InvoiceField.invoice_id == iid).delete(synchronize_session=False)
        db.query(PaymentRecord).filter(PaymentRecord.invoice_id == iid).delete(synchronize_session=False)
        mrs = db.query(MatchResult).filter(MatchResult.invoice_id == iid).all()
        for mr in mrs:
            db.query(MatchLineResult).filter(MatchLineResult.match_result_id == mr.id).delete(synchronize_session=False)
            db.delete(mr)
    ex_ids = [e.id for e in db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id).all()]
    for eid in ex_ids:
        db.query(ExceptionAction).filter(ExceptionAction.exception_id == eid).delete(synchronize_session=False)
        db.query(Approval).filter(Approval.exception_id == eid).delete(synchronize_session=False)
    db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id).delete(synchronize_session=False)
    doc_ids = [i.document_id for i in invs]
    for i in invs:
        db.delete(i)
    for did in set(doc_ids):
        doc = db.query(Document).filter(Document.id == did).first()
        if doc:
            db.delete(doc)
    for g in db.query(GoodsReceipt).filter(GoodsReceipt.org_id == org_id).all():
        for gl in db.query(GoodsReceiptLine).filter(GoodsReceiptLine.grn_id == g.id).all():
            db.query(QualityInspection).filter(QualityInspection.grn_line_id == gl.id).delete(synchronize_session=False)
        db.query(GoodsReceiptLine).filter(GoodsReceiptLine.grn_id == g.id).delete(synchronize_session=False)
        db.delete(g)
    for p in db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id).all():
        db.query(PurchaseOrderLine).filter(PurchaseOrderLine.po_id == p.id).delete(synchronize_session=False)
        db.delete(p)
    db.query(Supplier).filter(Supplier.org_id == org_id).delete(synchronize_session=False)
    db.query(AuditLog).filter(AuditLog.org_id == org_id).delete(synchronize_session=False)
    db.commit()


def generate_demo_data(db: Session, force: bool = False) -> dict:
    init_db()
    rng = random.Random(2026)
    today = date.today()

    org = db.query(Organization).filter(Organization.slug == DEMO_SLUG).first()
    if org and not force:
        has_data = (
            db.query(Supplier).filter(Supplier.org_id == org.id).count() >= 20
            and db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org.id).count() >= 30
            and db.query(Invoice).filter(Invoice.org_id == org.id).count() >= 20
        )
        if has_data:
            return {
                "status": "already_exists", "org_id": str(org.id),
                "org_name": org.name, "login": f"{DEMO_EMAIL} / {DEMO_PASSWORD}",
            }
        # Incomplete shell from an interrupted prior run — clean up demo org shell records and regenerate
        _purge_demo_org_records(db, org.id)
    if org and force:
        _purge_demo_org_records(db, org.id)

    if not org:
        org = Organization(
            slug=DEMO_SLUG, name="Perdana Auto Components Sdn Bhd",
            currency="MYR", timezone="Asia/Kuala_Lumpur", is_active=True,
        )
        db.add(org)
        db.flush()

    user = db.query(User).filter(User.email == DEMO_EMAIL).first()
    if not user:
        user = User(
            email=DEMO_EMAIL, full_name="Ahmad Razak (Demo Owner)",
            hashed_password=get_password_hash(DEMO_PASSWORD), role="admin", is_active=True,
        )
        db.add(user)
        db.flush()
    if not db.query(UserMembership).filter(UserMembership.user_id == user.id, UserMembership.org_id == org.id).first():
        db.add(UserMembership(user_id=user.id, org_id=org.id, role="admin"))
    if not db.query(TolerancePolicy).filter(TolerancePolicy.org_id == org.id).first():
        db.add(TolerancePolicy(org_id=org.id, pct=Decimal("0.02"), abs_amount=Decimal("25.00")))
    db.commit()

    suppliers: list[Supplier] = []
    for i, name in enumerate(SUPPLIER_NAMES):
        s = Supplier(
            org_id=org.id, display_name=name, legal_name=name,
            tax_id=f"CPT{100000 + i}", sst_number=f"W10-1808-{10000000 + i}",
            msme_status="msme", contact_email=f"accounts{i}@supplier-demo.example",
            bank_last4=str(1000 + i), is_active=True,
        )
        db.add(s)
        suppliers.append(s)
    db.flush()

    # ~30 POs across the past 3 months
    pos: list[tuple[PurchaseOrder, list[PurchaseOrderLine]]] = []
    for i in range(30):
        sup = suppliers[i % len(suppliers)]
        ordered_at = today - timedelta(days=rng.randint(1, 88))
        total = Decimal("0")
        lines = []
        used_idx: set[int] = set()
        for j in range(rng.choice([1, 2, 3])):
            ci = (i + j * 3) % len(ITEM_CATALOG)
            while ci in used_idx:
                ci = (ci + 1) % len(ITEM_CATALOG)
            used_idx.add(ci)
            desc, sku, uom, price = ITEM_CATALOG[ci]
            qty = Decimal(str(rng.choice([100, 200, 500, 1000, 1500])))
            amt = rm(qty * price)
            total += amt
            lines.append(PurchaseOrderLine(
                line_no=j + 1, description=desc, sku=sku, qty_ordered=qty, uom=uom,
                unit_price=price, amount=amt, qty_received_cumulative=Decimal("0"),
                qty_invoiced_cumulative=Decimal("0"), qty_accepted_cumulative=Decimal("0"),
                qty_rejected_cumulative=Decimal("0"),
            ))
        po = PurchaseOrder(
            org_id=org.id, supplier_id=sup.id, po_number=f"PO-{ordered_at.strftime('%Y%m')}-{i + 1:04d}",
            status="issued", ordered_at=ordered_at, delivery_date=ordered_at + timedelta(days=14),
            payment_terms="Net 30", currency="MYR", total_amount=rm(total), is_blanket=False,
        )
        db.add(po)
        db.flush()
        for pl in lines:
            pl.po_id = po.id
            db.add(pl)
        db.flush()
        pos.append((po, lines))

    # GRNs + quality inspections: short deliveries on idx 4/14 (70%), 2/11 (80%); rejections on 7/19 (15%)
    for idx, (po, lines) in enumerate(pos):
        if idx >= 27:
            continue  # open POs without GRN yet
        grn_date = po.ordered_at + timedelta(days=10)
        grn = GoodsReceipt(
            org_id=org.id, po_id=po.id, grn_number=f"GRN-{grn_date.strftime('%Y%m')}-{idx + 1:04d}",
            received_at=datetime(grn_date.year, grn_date.month, grn_date.day, 10, 30),
            warehouse_reference=f"WH-{['A', 'B', 'C'][idx % 3]}", source="manual",
        )
        db.add(grn)
        db.flush()
        acc_list = []
        for ln in lines:
            ordered = Decimal(str(ln.qty_ordered))
            recv_ratio = Decimal("0.70") if idx in (4, 14) else (Decimal("0.80") if idx in (2, 11) else Decimal("1.0"))
            rej_ratio = Decimal("0.15") if idx in (7, 19) else Decimal("0")
            recv_qty = (ordered * recv_ratio).quantize(Decimal("0.001"))
            rej_qty = (recv_qty * rej_ratio).quantize(Decimal("0.001"))
            acc_qty = recv_qty - rej_qty
            gl = GoodsReceiptLine(grn_id=grn.id, po_line_id=ln.id, qty_received=recv_qty, uom=ln.uom)
            db.add(gl)
            db.flush()
            db.add(QualityInspection(
                grn_line_id=gl.id, qty_inspected=recv_qty, qty_accepted=acc_qty,
                qty_rejected=rej_qty, qty_pending=Decimal("0"), inspection_date=grn_date,
                inspected_by=user.id, notes="Quality inspection" + (" — partial rejection" if rej_qty > 0 else ""),
            ))
            ln.qty_received_cumulative, ln.qty_accepted_cumulative, ln.qty_rejected_cumulative = recv_qty, acc_qty, rej_qty
            acc_list.append(acc_qty)
        po.status = "partially_fulfilled" if any(a < Decimal(str(l.qty_ordered)) for a, l in zip(acc_list, lines)) else "fulfilled"
    db.commit()

    summary = {"clean_paid": 0, "clean_approved": 0, "awaiting_approval": 0, "price_exception": 0, "qty_exception": 0, "duplicate": 0, "wrong_tax": 0, "scanned": 0}
    inv_counter = 0

    def make_db_invoice(po, lines, line_specs, inv_num, inv_date, due_date=None, tax_rate=None, tax_override=None):
        nonlocal inv_counter
        inv_counter += 1
        rate = Decimal(str(tax_rate)) if tax_rate is not None else Decimal("0.10")
        subtotal = rm(sum((Decimal(str(a)) for *_, a in line_specs), Decimal("0")))
        tax = rm(Decimal(str(tax_override))) if tax_override is not None else rm(subtotal * rate)
        total = rm(subtotal + tax)
        dd = due_date if due_date is not None else (inv_date + timedelta(days=30))
        sup_obj = next(s for s in suppliers if s.id == po.supplier_id)
        pdf_bytes = build_demo_pdf_bytes(
            sup_obj.display_name, inv_num, po.po_number, inv_date.isoformat(), line_specs,
            f"{subtotal:,.2f}", f"{tax:,.2f}", f"{total:,.2f}", tax_rate=rate, sst_number=sup_obj.sst_number,
        )
        doc = save_uploaded_file(db=db, org_id=org.id, filename=f"{inv_num}.pdf", content_type="application/pdf", file_bytes=pdf_bytes, actor_id=user.id)
        inv = Invoice(
            org_id=org.id, document_id=doc.id, supplier_id=po.supplier_id, po_id=po.id,
            invoice_number=inv_num, invoice_number_norm=normalize_invoice_number(inv_num),
            invoice_date=inv_date, due_date=dd,
            payment_terms="Net 30", currency="MYR", subtotal=subtotal, tax=tax, tax_rate=rate, freight=Decimal("0"),
            total=total, status="received", gate_passed=False, human_touches=0,
        )
        db.add(inv)
        db.flush()
        for idx_l, (desc, qty, uom, price, amt) in enumerate(line_specs, start=1):
            db.add(InvoiceLine(
                invoice_id=inv.id, line_no=idx_l, description=desc, qty=Decimal(str(qty)), uom=uom,
                unit_price=Decimal(str(price)), amount=Decimal(str(amt)),
                po_line_id=lines[idx_l - 1].id if idx_l - 1 < len(lines) else lines[0].id,
            ))
        db.add(InvoiceField(invoice_id=inv.id, field="tax_rate", value=str(rate), confidence=Decimal("1.000"), raw_confidence=Decimal("1.000"), source="rule", version=1, validation_status="validated"))
        db.commit()
        return inv

    def full_order_specs(lines):
        return [(l.description, Decimal(str(l.qty_ordered)), l.uom, Decimal(str(l.unit_price)), rm(Decimal(str(l.qty_ordered)) * Decimal(str(l.unit_price)))) for l in lines]

    def run_match_and_set_status(inv):
        m = match_invoice(db, inv, actor_id=user.id)
        if m.verdict != "clean" or Decimal(str(m.amount_at_risk or 0)) > Decimal("0"):
            generate_exceptions_from_match(db, inv, m, actor_id=user.id)
            inv.status = "exception"
        else:
            inv.status = "awaiting_approval"
        db.commit()
        return inv.status

    # 1. Paid in full (5 invoices, POs 0,1,3,5,8 — full accepted)
    for i in (0, 1, 3, 5, 8):
        po, lines = pos[i]
        inv_d = today - timedelta(days=rng.randint(35, 75))
        inv = make_db_invoice(po, lines, full_order_specs(lines), f"BP-INV-{inv_counter + 1:03d}", inv_d, due_date=inv_d + timedelta(days=30), tax_rate=sales_tax_rate_for(i))
        run_match_and_set_status(inv)
        inv.status = "approved"
        db.add(PaymentRecord(
            invoice_id=inv.id, amount=inv.total, currency="MYR", payment_date=inv_d + timedelta(days=25),
            status="paid", method="bank_transfer", reference=f"TT-{10000 + inv_counter}", created_by=user.id,
        ))
        inv.status = "paid"
        db.commit()
        summary["clean_paid"] += 1

    # 2. Approved clean invoices with varied due dates (Net 30 from invoice date so no contract_deviation)
    for po_idx, due_off in [(6, -20), (10, -5), (12, 5), (13, 15), (15, 25)]:
        po, lines = pos[po_idx]
        dd = today + timedelta(days=due_off)
        inv_d = dd - timedelta(days=30)
        inv = make_db_invoice(po, lines, full_order_specs(lines), f"BP-INV-{inv_counter + 1:03d}", inv_d, due_date=dd, tax_rate=sales_tax_rate_for(po_idx))
        st = run_match_and_set_status(inv)
        if st == "awaiting_approval":
            inv.status = "approved"
            db.commit()
            summary["clean_approved"] += 1
        else:
            summary["qty_exception"] += 1

    # 3. Awaiting approval (clean match, waiting for human click) — POs 16, 17, 18
    for po_idx in (16, 17, 18):
        po, lines = pos[po_idx]
        inv_d = today - timedelta(days=4)
        inv = make_db_invoice(po, lines, full_order_specs(lines), f"BP-INV-{inv_counter + 1:03d}", inv_d, due_date=inv_d + timedelta(days=30), tax_rate=sales_tax_rate_for(po_idx))
        st = run_match_and_set_status(inv)
        summary["awaiting_approval" if st == "awaiting_approval" else "qty_exception"] += 1

    # 4. Price increase exceptions (+12% billed vs PO) — POs 20, 21 (correct sales tax on billed amount)
    for po_idx in (20, 21):
        po, lines = pos[po_idx]
        spec = []
        for desc, qty, uom, price, _ in full_order_specs(lines):
            p_up = rm(price * Decimal("1.12"))
            spec.append((desc, qty, uom, p_up, rm(qty * p_up)))
        inv_d = today - timedelta(days=6)
        inv = make_db_invoice(po, lines, spec, f"BP-INV-{inv_counter + 1:03d}", inv_d, due_date=inv_d + timedelta(days=30), tax_rate=sales_tax_rate_for(po_idx))
        run_match_and_set_status(inv)
        summary["price_exception"] += 1

    # 5. Short-delivery quantity mismatch — POs 4, 14 received 70%, supplier bills 100% (correct sales tax)
    for po_idx in (4, 14):
        po, lines = pos[po_idx]
        inv_d = today - timedelta(days=8)
        inv = make_db_invoice(po, lines, full_order_specs(lines), f"BP-INV-{inv_counter + 1:03d}", inv_d, due_date=inv_d + timedelta(days=30), tax_rate=sales_tax_rate_for(po_idx))
        run_match_and_set_status(inv)
        summary["qty_exception"] += 1

    # 6. Duplicate invoice — exact copy of first paid invoice (same supplier & invoice number)
    first_inv = db.query(Invoice).filter(Invoice.org_id == org.id, Invoice.invoice_number == "BP-INV-001").first()
    dup_inv = Invoice(
        org_id=org.id, document_id=first_inv.document_id, supplier_id=first_inv.supplier_id, po_id=first_inv.po_id,
        invoice_number=first_inv.invoice_number, invoice_number_norm=first_inv.invoice_number_norm,
        invoice_date=today - timedelta(days=2), due_date=today + timedelta(days=28), payment_terms="Net 30",
        currency="MYR", subtotal=first_inv.subtotal, tax=first_inv.tax, tax_rate=first_inv.tax_rate, total=first_inv.total,
        status="exception", duplicate_of=first_inv.id, gate_passed=False,
    )
    db.add(dup_inv)
    db.flush()
    for ln in db.query(InvoiceLine).filter(InvoiceLine.invoice_id == first_inv.id).all():
        db.add(InvoiceLine(
            invoice_id=dup_inv.id, line_no=ln.line_no, description=ln.description, qty=ln.qty,
            uom=ln.uom, unit_price=ln.unit_price, amount=ln.amount, po_line_id=ln.po_line_id,
        ))
    db.add(ExceptionRecord(
        org_id=org.id, invoice_id=dup_inv.id, type="duplicate_invoice", status="open",
        amount_at_risk=float(dup_inv.total or 0),
        reason=f"Duplicate of paid invoice {first_inv.invoice_number} (same supplier & invoice number)",
        recommended_resolution="Reject duplicate — payment already made",
        assigned_role="controller", sla_due_at=datetime.now(timezone.utc) + timedelta(days=1),
    ))
    db.commit()
    summary["duplicate"] += 1

    # 7. Exactly ONE deliberate wrong-tax invoice — clean PO/receipt/price/qty/terms, but PDF prints "SST 10%" with a 5% tax amount
    po_w, lines_w = pos[23]
    spec_w = full_order_specs(lines_w)
    sub_w = rm(sum(x[4] for x in spec_w))
    inv_w = make_db_invoice(
        po_w, lines_w, spec_w, f"BP-INV-{inv_counter + 1:03d}", today - timedelta(days=3),
        due_date=today + timedelta(days=27), tax_rate=Decimal("0.10"), tax_override=rm(sub_w * Decimal("0.05")),
    )
    run_match_and_set_status(inv_w)
    summary["wrong_tax"] += 1

    # 8. Real SCANNED invoice PDF (image-only) processed through the actual OCR extraction pipeline (clean 10% sales tax)
    po_s, lines_s = pos[22]
    sup_obj_s = next(s for s in suppliers if s.id == po_s.supplier_id)
    sup_s = sup_obj_s.display_name
    inv_no_s = f"SCAN-{today.strftime('%Y%m')}-001"
    spec_s = full_order_specs(lines_s)
    sub_s = rm(sum(x[4] for x in spec_s))
    rate_s = Decimal("0.10")
    tax_s = rm(sub_s * rate_s)
    tot_s = rm(sub_s + tax_s)
    scan_pdf = build_scanned_pdf_bytes(build_demo_pdf_bytes(
        sup_s, inv_no_s, po_s.po_number, today.isoformat(), spec_s, f"{sub_s:,.2f}", f"{tax_s:,.2f}", f"{tot_s:,.2f}",
        tax_rate=rate_s, sst_number=sup_obj_s.sst_number,
    ))
    doc_scan = save_uploaded_file(db=db, org_id=org.id, filename=f"{inv_no_s}_scan.pdf", content_type="application/pdf", file_bytes=scan_pdf, actor_id=user.id)
    inv_scan = create_invoice_from_document(
        db=db, org_id=org.id, document_id=doc_scan.id,
        manual_overrides={"po_number": po_s.po_number},  # PO ref known on packing slip
        actor_id=user.id, use_llm_fallback=False, ocr_provider=None,
    )
    if inv_scan.supplier_id is None:
        inv_scan.supplier_id = po_s.supplier_id
    if inv_scan.po_id is None:
        inv_scan.po_id = po_s.id
    db.commit()
    if inv_scan.status != "extraction_review":
        st = run_match_and_set_status(inv_scan)
        summary["awaiting_approval" if st == "awaiting_approval" else "qty_exception"] += 1
    summary["scanned"] += 1

    return {
        "status": "created", "org_id": str(org.id), "org_name": org.name,
        "suppliers": len(suppliers), "purchase_orders": len(pos),
        "invoices": db.query(Invoice).filter(Invoice.org_id == org.id).count(),
        "scenarios": summary, "login": f"{DEMO_EMAIL} / {DEMO_PASSWORD}",
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Regenerate demo org only (other orgs untouched)")
    args = parser.parse_args()
    from app.config import settings

    if settings.is_production:
        raise SystemExit("Refusing to generate demo data in a production database.")
    db = SessionLocal()
    try:
        print("Demo data:", generate_demo_data(db, force=args.force))
    finally:
        db.close()
