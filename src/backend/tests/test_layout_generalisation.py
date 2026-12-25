"""Layout generalisation: ordinary invoice layouts that differ from our own generator.

Pattern under test (all digital PDFs):
- header as a two-column "label | value" block,
- line table with a leading "#" column and a "Tax %" column before the line total,
- totals in a right-hand block as "label ...... CUR amount" (separate text runs),
- a tax-registration-number line that contains digits (must never be read as an amount),
- locale number formats (1.234,56) and zero-decimal currencies.
"""
from decimal import Decimal

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.services.invoice_pipeline import run_invoice_extraction
from app.services.tax_engine import validate_invoice_global


def _fmt(x, eu=False, dec=2):
    s = f"{x:,.{dec}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".") if eu else s


def _render(path, seller, id_line, number, cur, lines, totals, eu=False, dec=2):
    W, H = A4
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica-Bold", 14); c.drawString(50, H - 50, seller)
    c.setFont("Helvetica", 9); c.drawString(50, H - 64, id_line)
    y = H - 96
    for k, v in (("Invoice No.", number), ("Issue date", "2026-11-30"), ("Terms", "Net 30")):
        c.drawString(50, y, k); c.drawString(160, y, v); y -= 14
    y -= 18
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, y, "#"); c.drawString(70, y, "Description")
    c.drawRightString(335, y, "Qty"); c.drawRightString(410, y, "Unit price")
    c.drawRightString(470, y, "Tax %"); c.drawRightString(W - 50, y, "Amount")
    y -= 15; c.setFont("Helvetica", 9)
    for i, (desc, qty, price, rate) in enumerate(lines, 1):
        c.drawString(50, y, str(i)); c.drawString(70, y, desc)
        c.drawRightString(335, y, str(qty)); c.drawRightString(410, y, _fmt(price, eu, dec))
        c.drawRightString(470, y, rate); c.drawRightString(W - 50, y, _fmt(qty * price, eu, dec))
        y -= 14
    y -= 12
    for label, amount in totals:
        c.drawString(320, y, label); c.drawRightString(W - 50, y, f"{cur} {_fmt(amount, eu, dec)}"); y -= 14
    c.save()


CASES = [
    # name, seller, id line, cur, lines, totals(label, amount), eu, dec, expected (subtotal, tax, total), verdict
    ("de_vat19_eu_format", "Nordwerk Antriebe GmbH", "USt-IdNr.: DE811569869", "EUR",
     [("Getriebemotor GM-40", 3, 1180.40, "19%")],
     [("Net amount", 3541.20), ("VAT 19%", 672.83), ("Total due", 4214.03)], True, 2,
     ("3541.20", "672.83", "4214.03"), "pass"),
    ("sg_gst9_regno_letters", "Harbourline Components Pte Ltd", "GST Registration No: 201912345K", "SGD",
     [("Sensor bracket SB-2", 150, 8.20, "9%"), ("Mounting kit", 10, 31.00, "9%")],
     [("Sub-total", 1540.00), ("GST 9%", 138.60), ("Total payable", 1678.60)], False, 2,
     ("1540.00", "138.60", "1678.60"), "pass"),
    ("sg_gst7_superseded", "Harbourline Components Pte Ltd", "GST Registration No: 201912345K", "SGD",
     [("Sensor bracket SB-2", 150, 8.20, "7%")],
     [("Sub-total", 1230.00), ("GST 7%", 86.10), ("Total payable", 1316.10)], False, 2,
     ("1230.00", "86.10", "1316.10"), "flag"),
    ("au_gst10_abn_spaces", "Coastline Hydraulics Pty Ltd", "ABN: 12 004 044 937", "AUD",
     [("Hose assembly 3/8in", 60, 14.50, "10%")],
     [("Subtotal (ex GST)", 870.00), ("GST 10%", 87.00), ("Total (inc GST)", 957.00)], False, 2,
     ("870.00", "87.00", "957.00"), "pass"),
    ("jp_jpy_zero_decimal", "Tokai Kogyo KK", "Registration No.: T9876543210987", "JPY",
     [("Linear guide LG-15", 4, 12800, "10%")],
     [("Subtotal", 51200), ("Consumption tax 10%", 5120), ("Total", 56320)], False, 0,
     ("51200", "5120", "56320"), "pass"),
    ("jp_two_consumption_tax_bands", "Mikawa Seimitsu KK", "Registration No.: T5555123456789", "JPY",
     [("Ball screw BS-12", 3, 18000, "10%"), ("Staff canteen meals", 30, 700, "8%")],
     [("Subtotal", 75000), ("Consumption tax 10%", 5400), ("Consumption tax 8%", 1680), ("Amount due", 82080)], False, 0,
     ("75000", "7080", "82080"), "pass"),
    ("in_igst_model_number_in_description", "Narmada Valves Pvt Ltd", "GSTIN: 24AAACN1234F1Z9", "INR",
     [("Gate valve DN80", 80, 1250.00, "18%")],
     [("Taxable value", 100000.00), ("IGST 18%", 18000.00), ("Amount due", 118000.00)], False, 2,
     ("100000.00", "18000.00", "118000.00"), "pass"),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_ordinary_layout_is_read_and_validated(tmp_path, case):
    name, seller, id_line, cur, lines, totals, eu, dec, expected, verdict = case
    pdf = tmp_path / f"{name}.pdf"
    _render(pdf, seller, id_line, f"{name.upper()[:6]}-1", cur, lines, totals, eu, dec)

    r = run_invoice_extraction(str(pdf), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    got = {k: (r.fields[k].value if k in r.fields else None) for k in ("subtotal", "tax", "total")}
    want = dict(zip(("subtotal", "tax", "total"), (Decimal(v) for v in expected)))
    assert {k: (Decimal(str(v)) if v is not None else None) for k, v in got.items()} == want, got

    assert len(r.line_items) == len(lines)
    for li, (desc, qty, price, _rate) in zip(r.line_items, lines):
        assert Decimal(str(li["qty"])) == Decimal(str(qty))
        assert Decimal(str(li["unit_price"])) == Decimal(str(price)).quantize(Decimal(1) / (10 ** dec) if dec else Decimal(1))
        assert Decimal(str(li["amount"])) == (Decimal(str(qty)) * Decimal(str(price))).quantize(Decimal(1) / (10 ** dec) if dec else Decimal(1))

    inv = {"subtotal": got["subtotal"], "tax": got["tax"], "total": got["total"], "currency": cur}
    tv = validate_invoice_global(inv, r.line_items, doc_text=r.full_text, currency=cur)
    assert tv["verdict"] == verdict, tv


def test_tax_registration_digits_never_become_an_amount(tmp_path):
    pdf = tmp_path / "taxid.pdf"
    _render(pdf, "Nordwerk Antriebe GmbH", "USt-IdNr.: DE811569869", "NW-77", "EUR",
            [("Getriebemotor GM-40", 1, 500.00, "19%")],
            [("Net amount", 500.00), ("VAT 19%", 95.00), ("Total due", 595.00)], eu=True)
    r = run_invoice_extraction(str(pdf), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    for k in ("subtotal", "tax", "total"):
        if k in r.fields:
            assert Decimal(str(r.fields[k].value)) < Decimal("100000"), (k, r.fields[k].value)
