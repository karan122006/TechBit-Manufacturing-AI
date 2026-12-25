"""Totals row printing net, tax and gross side by side (Katanaml-style summary)."""
from decimal import Decimal

from reportlab.pdfgen import canvas

from app.services.invoice_pipeline import run_invoice_extraction


def _pdf(path, total_row):
    c = canvas.Canvas(str(path))
    y = 800
    for line in ["Bradley-Andrade LLC", "Invoice no: 97159829", "Date of issue: 09/18/2015", "ITEMS",
                 "No. Description Qty Net price Net worth VAT [%] Gross worth",
                 "1. Chess table top 2,00 444,60 889,20 10% 978,12", "SUMMARY",
                 "VAT [%] Net worth VAT Gross worth", total_row]:
        c.drawString(40, y, line)
        y -= 22
    c.save()


def test_total_row_with_net_tax_gross_is_read_when_it_adds_up(tmp_path):
    p = tmp_path / "kat.pdf"
    _pdf(p, "Total $ 889,20 $ 88,92 $ 978,12")
    r = run_invoice_extraction(str(p), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    got = {k: Decimal(str(r.fields[k].value)) for k in ("subtotal", "tax", "total") if k in r.fields}
    assert got == {"subtotal": Decimal("889.20"), "tax": Decimal("88.92"), "total": Decimal("978.12")}, got


def test_total_row_that_does_not_add_up_is_not_split(tmp_path):
    p = tmp_path / "kat_bad.pdf"
    _pdf(p, "Total $ 889,20 $ 50,00 $ 978,12")
    r = run_invoice_extraction(str(p), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    assert not (Decimal(str(r.fields["tax"].value)) == Decimal("50.00") if "tax" in r.fields else False)
