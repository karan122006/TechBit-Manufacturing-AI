"""Generate 40 realistic Malaysian supplier invoice documents + ground-truth labels.

Corpus mix:
  - 16 digital PDFs (embedded text layer)
  - 12 scanned PDFs (image-only PDF, no text layer, slight scan noise)
  - 12 phone photos (.jpg with rotation, lighting gradient, blur, JPEG compression)

Licences: reportlab (BSD), Pillow (MIT-CMU), pypdfium2 (Apache-2.0/BSD-3-Clause).
"""
from __future__ import annotations

import io
import json
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageEnhance, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BASE_DIR = Path(__file__).resolve().parents[2]
CORPUS_DIR = BASE_DIR / "data" / "eval_corpus"
CORPUS_DIR.mkdir(parents=True, exist_ok=True)
DIGITAL_DIR = CORPUS_DIR / "digital_pdf"
SCAN_DIR = CORPUS_DIR / "scanned_pdf"
PHOTO_DIR = CORPUS_DIR / "phone_photo"
for d in (DIGITAL_DIR, SCAN_DIR, PHOTO_DIR):
    d.mkdir(parents=True, exist_ok=True)

rng = random.Random(20261223)

SUPPLIERS = [
    "Berjaya Precision Parts Sdn Bhd",
    "Selangor Polymer Industries Sdn Bhd",
    "Sinar Elektronik Sdn Bhd",
    "Mega Metal Fabrication Sdn Bhd",
    "Penang Industrial Supplies Sdn Bhd",
    "Klang Valley Hardware Sdn Bhd",
    "Nusantara Rubber Products Sdn Bhd",
    "Perak Alloy Casting Sdn Bhd",
    "Sri Muda Packaging Industries Sdn Bhd",
    "Johor Fasteners Manufacturing Sdn Bhd",
    "Kemaman Marine Supplies Sdn Bhd",
    "Cyberjaya Components Sdn Bhd",
    "Ipoh Spring Industries Sdn Bhd",
    "Seremban Tooling Sdn Bhd",
    "Kuantan Industrial Plastics Sdn Bhd",
    "Alor Setar Metalworks Sdn Bhd",
    "Shah Alam Coatings Sdn Bhd",
    "Butterworth Electronic Supply Sdn Bhd",
    "Malacca Precision Engineering Sdn Bhd",
    "Kota Kinabalu Industrial Parts Sdn Bhd",
]

BUYERS = [
    "Proton Axis Manufacturing Sdn Bhd",
    "Perdana Auto Components Sdn Bhd",
    "Taman Perindustrian Maju Sdn Bhd",
]

ITEMS_POOL = [
    ("Brake Pad Set Front", "BP-F201", "pieces", 28.50),
    ("Hydraulic Hose 3/4 inch", "HH-34", "metres", 45.00),
    ("Polypropylene Resin PP512", "PP-512", "kg", 8.60),
    ("ABS Granules Black", "ABS-BLK", "kg", 11.20),
    ("M6 Hex Socket Bolts", "BOLT-M6", "boxes", 65.00),
    ("Ball Bearing 6204-2RS", "BRG-6204", "pieces", 14.75),
    ("Aluminium Extrusion 6061", "AL-6061", "kg", 22.40),
    ("Copper Coil Wire 2.5mm", "CU-25", "tonnes", 24500.00),
    ("Silicone Sealant Grey", "SIL-GRY", "litres", 32.00),
    ("Gearbox Shaft 45mm", "GB-S45", "pieces", 185.00),
    ("CNC Milling Insert CNMG", "CNMG-1204", "pieces", 62.00),
    ("Servo Motor Driver 750W", "SRV-750", "pieces", 1450.00),
    ("Hydraulic Oil ISO 46", "OIL-46", "litres", 18.50),
    ("Cutting Fluid Concentrate", "CF-101", "litres", 42.00),
    ("Moulded Bushing NBR70", "BSH-N70", "pieces", 3.85),
    ("Powder Coating RAL9005", "PC-BLK", "kg", 26.00),
]

USD_ITEMS = [
    ("Precision Ball Bearing", "BRG-US-01", "pieces", 4.25),
    ("Tungsten Carbide Tip", "TC-TIP-8", "pieces", 18.60),
    ("Sealing Ring Viton", "VIT-44", "pieces", 2.80),
]


def money(d: Decimal) -> str:
    return f"{d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def make_myinvois_uid() -> str:
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    # LHDN MyInvois UID is typically 36-char alphanumeric string
    return "".join(rng.choice(chars) for _ in range(36))


def render_template(c: canvas.Canvas, tmpl: int, meta: dict, items: list, totals: dict, buyer: str):
    w, h = A4
    sup = meta["supplier_name"]
    cur = meta["currency"]
    cur_prefix = f"{cur} " if cur != "MYR" else "RM "

    c.setTitle("Invoice")

    if tmpl == 0:
        # Classic Tax Invoice — header left, meta right, 6-col table
        c.setFont("Helvetica-Bold", 14)
        c.drawString(40, 795, sup)
        c.setFont("Helvetica", 9)
        c.drawString(40, 780, "Lot 12, Jalan Perindustrian 3, Shah Alam, Selangor")
        c.drawString(40, 768, "Tel: 03-5566 8899  SST No: W10-1808-12345678")
        c.setFont("Helvetica-Bold", 16)
        c.drawRightString(550, 795, "TAX INVOICE")
        c.setFont("Helvetica", 10)
        c.drawRightString(550, 770, f"Invoice No: {meta['invoice_number']}")
        c.drawRightString(550, 754, f"Date: {meta['inv_date_disp']}")
        c.drawRightString(550, 738, f"Due Date: {meta['due_date_disp']}")
        c.drawRightString(550, 722, f"PO No: {meta['po_number']}")

        c.setFont("Helvetica-Bold", 9)
        c.drawString(40, 735, "Bill To:")
        c.setFont("Helvetica", 9)
        c.drawString(40, 722, buyer)

        # Table header
        c.setFont("Helvetica-Bold", 9)
        c.drawString(40, 680, "Item / Description")
        c.drawRightString(320, 680, "Qty")
        c.drawString(335, 680, "UOM")
        c.drawRightString(435, 680, f"Unit Price ({cur})")
        c.drawRightString(545, 680, f"Amount ({cur})")

        y = 660
        c.setFont("Helvetica", 9)
        for it in items:
            c.drawString(40, y, it["description"])
            c.drawRightString(320, y, str(it["qty_disp"]))
            c.drawString(335, y, it["uom_disp"])
            c.drawRightString(435, y, f"{cur_prefix}{it['price_disp']}")
            c.drawRightString(545, y, f"{cur_prefix}{it['amt_disp']}")
            y -= 20

        y_sum = y - 20
        c.drawString(410, y_sum, "Subtotal:")
        c.drawRightString(545, y_sum, f"{cur_prefix}{totals['subtotal_disp']}")
        c.drawString(410, y_sum - 18, f"{totals['tax_label']}:")
        c.drawRightString(545, y_sum - 18, f"{cur_prefix}{totals['tax_disp']}")
        c.setFont("Helvetica-Bold", 10)
        c.drawString(410, y_sum - 38, "Grand Total:")
        c.drawRightString(545, y_sum - 38, f"{cur_prefix}{totals['total_disp']}")

        if meta.get("myinvois_uid"):
            c.setFont("Helvetica", 8)
            c.drawString(40, y_sum - 38, f"MyInvois UID: {meta['myinvois_uid']}")
        c.setFont("Helvetica", 9)
        c.drawString(40, 40, "Payment Terms: Net 30  |  Bank: Maybank Berhad 1234-5678-9012")

    elif tmpl == 1:
        # Compact industrial — From label, Description / Qty / Unit Price / Amount (4 cols, no UOM)
        c.setFont("Helvetica-Bold", 13)
        c.drawString(40, 795, f"Supplier: {sup}")
        c.setFont("Helvetica-Bold", 15)
        c.drawRightString(555, 795, "INVOICE")
        c.setFont("Helvetica", 10)
        c.drawString(40, 765, f"Bill Ref: {meta['invoice_number']}")
        c.drawString(40, 748, f"Invoice Date: {meta['inv_date_disp']}")
        c.drawString(40, 731, f"Order Ref: {meta['po_number']}")
        c.drawString(320, 765, f"Customer: {buyer}")
        c.drawString(320, 748, f"Payment Terms: {meta['terms']}")
        c.drawString(320, 731, f"Delivery Date: {meta['del_date_disp']}")

        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, 695, "Description")
        c.drawRightString(360, 695, "Quantity")
        c.drawRightString(455, 695, f"Rate ({cur})")
        c.drawRightString(555, 695, "Total")

        y = 675
        c.setFont("Helvetica", 10)
        for it in items:
            c.drawString(40, y, it["description"])
            c.drawRightString(360, y, str(it["qty_disp"]))
            c.drawRightString(455, y, it["price_disp"])
            c.drawRightString(555, y, it["amt_disp"])
            y -= 22

        c.drawRightString(555, y - 12, f"Subtotal  {cur_prefix}{totals['subtotal_disp']}")
        c.drawRightString(555, y - 30, f"SST {totals['tax_pct']}%  {cur_prefix}{totals['tax_disp']}")
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(555, y - 52, f"Total Payable  {cur_prefix}{totals['total_disp']}")

        if meta.get("myinvois_uid"):
            c.setFont("Helvetica", 9)
            c.drawString(40, y - 30, f"MyInvois: {meta['myinvois_uid']}")

    elif tmpl == 2:
        # P.O. Number / Issued Date / Due On Receipt, 5-col with SKU
        c.setFont("Helvetica-Bold", 14)
        c.drawString(40, 800, sup)
        c.setFont("Helvetica", 10)
        c.drawString(40, 772, f"From: {sup}")
        c.drawString(40, 756, f"To: {buyer}")

        c.setFont("Helvetica-Bold", 12)
        c.drawString(360, 790, "COMMERCIAL INVOICE")
        c.setFont("Helvetica", 10)
        c.drawString(360, 770, f"Tax Invoice No. {meta['invoice_number']}")
        c.drawString(360, 754, f"Invoice Date {meta['inv_date_disp']}")
        c.drawString(360, 738, f"Due Date {meta['due_date_disp']}")
        c.drawString(360, 722, f"Purchase Order {meta['po_number']}")

        c.setFont("Helvetica-Bold", 9)
        c.drawString(40, 680, "SKU")
        c.drawString(110, 680, "Particulars")
        c.drawRightString(350, 680, "Qty")
        c.drawRightString(440, 680, "Unit Price")
        c.drawRightString(550, 680, "Amount (RM)")

        y = 660
        c.setFont("Helvetica", 9)
        for it in items:
            c.drawString(40, y, it["sku"])
            c.drawString(110, y, it["description"])
            c.drawRightString(350, y, f"{it['qty_disp']} {it['uom_disp']}")
            c.drawRightString(440, y, it["price_disp"])
            c.drawRightString(550, y, it["amt_disp"])
            y -= 20

        c.drawString(420, y - 10, "Subtotal")
        c.drawRightString(550, y - 10, totals["subtotal_disp"])
        c.drawString(420, y - 28, totals["tax_label"])
        c.drawRightString(550, y - 28, totals["tax_disp"])
        c.setFont("Helvetica-Bold", 11)
        c.drawString(420, y - 48, "Amount Due")
        c.drawRightString(550, y - 48, totals["total_disp"])

        if meta.get("myinvois_uid"):
            c.setFont("Helvetica", 8)
            c.drawString(40, y - 30, f"LHDN UID: {meta['myinvois_uid']}")

    elif tmpl == 3:
        # Multi-line wrapped-style parts invoice with dates in DD MMM YYYY
        c.setFont("Helvetica-Bold", 15)
        c.drawString(40, 795, sup)
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(555, 795, "INVOICE")
        c.setFont("Helvetica", 10)
        c.drawString(40, 770, f"No. {meta['invoice_number']}")
        c.drawString(40, 753, f"Date: {meta['inv_date_disp']}")
        c.drawString(40, 736, f"PO Ref: {meta['po_number']}")
        c.drawString(330, 770, f"Bill To: {buyer}")
        c.drawString(330, 753, f"Terms: {meta['terms']}")

        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, 700, "Material Description")
        c.drawRightString(345, 700, "Qty")
        c.drawString(360, 700, "Unit")
        c.drawRightString(455, 700, "Price")
        c.drawRightString(555, 700, "Amount")

        y = 680
        c.setFont("Helvetica", 10)
        for it in items:
            c.drawString(40, y, f"{it['sku']} {it['description']}")
            c.drawRightString(345, y, str(it["qty_disp"]))
            c.drawString(360, y, it["uom_disp"])
            c.drawRightString(455, y, it["price_disp"])
            c.drawRightString(555, y, it["amt_disp"])
            y -= 21

        c.setFont("Helvetica", 10)
        c.drawRightString(555, y - 8, f"Sub-Total {cur_prefix}{totals['subtotal_disp']}")
        c.drawRightString(555, y - 24, f"GST {cur_prefix}{totals['tax_disp']}")
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(555, y - 44, f"Total {cur_prefix}{totals['total_disp']}")
        if meta.get("myinvois_uid"):
            c.setFont("Helvetica", 8)
            c.drawString(40, y - 24, f"UID: {meta['myinvois_uid']}")


def generate_one(idx: int, kind: str, item_offset: int) -> dict:
    t0_date = date(2026, 8, 3) + timedelta(days=(idx * 2) % 90)
    due = t0_date + timedelta(days=30)
    due_alt = t0_date + timedelta(days=60)
    terms = rng.choice(["Net 30", "Net 60", "30 days"])

    supplier = SUPPLIERS[idx % len(SUPPLIERS)]
    buyer = BUYERS[idx % len(BUYERS)]
    cur = "USD" if idx % 10 == 9 else "MYR"
    pool = USD_ITEMS if cur == "USD" else ITEMS_POOL
    n_lines = rng.choice([1, 2, 3, 4])

    items_gt = []
    items_disp = []
    subtotal = Decimal("0")
    used = set()
    for j in range(n_lines):
        it = pool[(item_offset + j) % len(pool)]
        while it[1] in used:
            item_offset += 1
            it = pool[(item_offset + j) % len(pool)]
        used.add(it[1])
        qty = Decimal(str(rng.choice([5, 10, 20, 25, 50, 100, 120, 250, 500])))
        up = Decimal(str(it[3]))
        amt = (qty * up).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subtotal += amt

        uom = it[2]
        uom_disp = uom
        price_disp = money(up) if up < 1000 else f"{money(up)}"
        qty_disp = str(qty)

        items_gt.append({
            "description": it[0],
            "sku": it[1],
            "qty": float(qty),
            "unit_price": float(up),
            "amount": float(amt),
        })
        items_disp.append({
            "description": it[0],
            "sku": it[1],
            "qty_disp": qty_disp,
            "uom": uom,
            "uom_disp": uom_disp,
            "price_disp": price_disp,
            "amt_disp": money(amt),
        })

    tax_rate = Decimal("0") if cur == "USD" else Decimal(rng.choice([0, 6]))
    tax = (subtotal * tax_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    total = subtotal + tax

    inv_num = f"INV-2026-{1000 + idx}"
    uid = make_myinvois_uid() if idx % 5 != 4 else None

    # Date display formats varied across templates
    date_formats = [
        t0_date.isoformat(),
        t0_date.strftime("%d/%m/%Y"),
        t0_date.strftime("%d %b %Y"),
    ]
    due_formats = [
        due.isoformat(),
        due.strftime("%d/%m/%Y"),
        due.strftime("%d %b %Y"),
    ]
    tmpl = idx % 4
    inv_disp = date_formats[tmpl % 3]
    due_disp = due_formats[tmpl % 3]

    meta = {
        "supplier_name": supplier,
        "invoice_number": inv_num,
        "po_number": f"PO-2026-{2000 + idx}",
        "inv_date_disp": inv_disp,
        "due_date_disp": due_disp,
        "del_date_disp": t0_date.isoformat(),
        "currency": cur,
        "terms": terms,
        "myinvois_uid": uid,
    }
    totals = {
        "subtotal_disp": money(subtotal),
        "tax_disp": money(tax),
        "total_disp": money(total),
        "tax_pct": int(tax_rate),
        "tax_label": f"SST {int(tax_rate)}%" if tax_rate > 0 else "Tax (Exempt 0%)",
    }

    # Draw PDF to temp bytes
    pdf_path_tmp = CORPUS_DIR / f"_tmp_{idx}.pdf"
    c = canvas.Canvas(str(pdf_path_tmp), pagesize=A4)
    render_template(c, tmpl, meta, items_disp, totals, buyer)
    c.showPage()
    c.save()

    rel_file = None
    if kind == "digital_pdf":
        dest = DIGITAL_DIR / f"{inv_num}.pdf"
        Path(pdf_path_tmp).replace(dest)
        rel_file = str(dest.relative_to(BASE_DIR)).replace("\\", "/")
    elif kind == "scanned_pdf":
        # Render to PNG via pypdfium2 and re-save image-only PDF (NO text layer)
        doc = pdfium.PdfDocument(str(pdf_path_tmp))
        pil = doc[0].render(scale=150 / 72).to_pil().convert("RGB")
        # Slight scan noise + contrast shift
        pil = ImageEnhance.Contrast(pil).enhance(0.95)
        pil = pil.filter(ImageFilter.GaussianBlur(radius=0.4))
        dest = SCAN_DIR / f"{inv_num}_scan.pdf"
        pil.save(str(dest), format="PDF", resolution=150.0)
        rel_file = str(dest.relative_to(BASE_DIR)).replace("\\", "/")
        doc.close()
    else:
        # Phone photo: render at 120 DPI, rotate slightly, add background border, lighting gradient, blur, JPEG
        doc = pdfium.PdfDocument(str(pdf_path_tmp))
        pil = doc[0].render(scale=120 / 72).to_pil().convert("RGB")
        pil = pil.rotate(rng.uniform(-3.0, 3.0), expand=True, fillcolor=(95, 92, 88))
        # Crop slightly like a phone framing
        w, h = pil.size
        pil = pil.crop((int(w * 0.02), int(h * 0.01), int(w * 0.98), int(h * 0.99)))
        # Lighting gradient overlay
        px = pil.load()
        for yy in range(pil.size[1]):
            factor = 1.0 - 0.18 * (yy / pil.size[1])
            for xx in range(0, pil.size[0], 2):
                pass  # Skip slow per-pixel loop — use PIL multiply with gradient image below
        grad = Image.new("L", pil.size, 255)
        import numpy as np
        arr = np.tile(np.linspace(255, 205, pil.size[1], dtype=np.uint8)[:, None], (1, pil.size[0]))
        grad = Image.fromarray(arr, mode="L")
        pil = Image.composite(pil, Image.new("RGB", pil.size, (20, 20, 20)), grad)
        pil = pil.filter(ImageFilter.GaussianBlur(radius=0.65))
        pil = ImageEnhance.Contrast(pil).enhance(0.92)
        dest = PHOTO_DIR / f"{inv_num}_photo.jpg"
        pil.save(str(dest), format="JPEG", quality=65)
        rel_file = str(dest.relative_to(BASE_DIR)).replace("\\", "/")
        doc.close()

    Path(pdf_path_tmp).unlink(missing_ok=True)

    gt = {
        "id": idx,
        "kind": kind,
        "file": rel_file,
        "mime": "image/jpeg" if kind == "phone_photo" else "application/pdf",
        "fields": {
            "supplier_name": supplier,
            "invoice_number": inv_num,
            "invoice_date": t0_date.isoformat(),
            "due_date": (due_alt if terms == "Net 60" else due).isoformat(),
            "po_number": meta["po_number"],
            "subtotal": float(subtotal),
            "tax": float(tax),
            "total": float(total),
            "myinvois_uid": uid,
        },
        "lines": items_gt,
    }
    # Fix due_date ground truth to match rendered due_disp (due or due_alt)
    actual_due_date = date.fromisoformat(due_disp) if "-" in due_disp else None
    # Compute cleanly from display string using field_parser's date parser logic
    from datetime import datetime
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y"):
        try:
            parsed_due = datetime.strptime(due_disp, fmt).date()
            gt["fields"]["due_date"] = parsed_due.isoformat()
            break
        except ValueError:
            continue

    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y"):
        try:
            parsed_inv = datetime.strptime(inv_disp, fmt).date()
            gt["fields"]["invoice_date"] = parsed_inv.isoformat()
            break
        except ValueError:
            continue

    # Fix ground truth: only label due_date if a due date is actually printed on this template
    # Templates 1 and 3 do not print Due Date (they show Delivery Date / Terms only).
    if tmpl in (1, 3):
        gt["fields"]["due_date"] = None

    return gt


def main():
    all_gt = []
    kinds = ["digital_pdf"] * 16 + ["scanned_pdf"] * 12 + ["phone_photo"] * 12
    for i, kind in enumerate(kinds):
        gt = generate_one(i, kind, i * 3)
        all_gt.append(gt)

    labels_path = CORPUS_DIR / "labels.json"
    labels_path.write_text(json.dumps(all_gt, indent=2), encoding="utf-8")
    counts = {k: sum(1 for x in all_gt if x["kind"] == k) for k in ("digital_pdf", "scanned_pdf", "phone_photo")}
    print(f"Generated {len(all_gt)} invoices at {CORPUS_DIR}: {counts}")


if __name__ == "__main__":
    main()
