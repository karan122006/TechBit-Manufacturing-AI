"""One tax decision: the gate, the upload flow and the buyer kit must agree."""
from decimal import Decimal

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.services.extraction_gate import evaluate_extraction_gate
from app.services.invoice_assessment import assess_extracted
from app.services.invoice_pipeline import run_invoice_extraction


def _mixed_rate_pdf(path, vat_low="7.00"):
    W, H = A4
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica-Bold", 14); c.drawString(50, H - 50, "Elbtal Maschinenteile GmbH")
    c.setFont("Helvetica", 9); c.drawString(50, H - 64, "USt-IdNr.: DE298765431")
    for i, (k, v) in enumerate((("Invoice No.", "ET-2201"), ("Issue date", "2026-11-28"))):
        c.drawString(50, H - 96 - 14 * i, k); c.drawString(160, H - 96 - 14 * i, v)
    y = H - 150
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, y, "Description"); c.drawRightString(335, y, "Qty")
    c.drawRightString(410, y, "Unit price"); c.drawRightString(W - 50, y, "Amount")
    c.setFont("Helvetica", 9)
    for desc, q, p in (("Spindle motor", 2, 800.00), ("Service manual (book)", 2, 50.00)):
        y -= 14
        c.drawString(50, y, desc); c.drawRightString(335, y, str(q))
        c.drawRightString(410, y, f"{p:.2f}"); c.drawRightString(W - 50, y, f"{q * p:,.2f}")
    y -= 26
    for label, amt in (("Net amount", "1,700.00"), ("VAT 19% on 1,600.00", "304.00"),
                       (f"VAT 7% on 100.00", vat_low), ("Total due", f"{1700 + 304 + float(vat_low):,.2f}")):
        c.drawString(320, y, label); c.drawRightString(W - 50, y, f"EUR {amt}"); y -= 14
    c.save()


def test_gate_defers_to_tax_verdict_for_multi_rate_invoices():
    def f(v):
        return {"value": v, "confidence": Decimal("0.99"), "validation_status": "validated", "source": "ocr"}
    fields = {"subtotal": f("1700.00"), "tax": f("311.00"), "total": f("2011.00")}
    lines = [{"qty": Decimal("2"), "unit_price": Decimal("800"), "amount": Decimal("1600")},
             {"qty": Decimal("2"), "unit_price": Decimal("50"), "amount": Decimal("100")}]
    # Legacy rule (no verdict): 311/1700 = 18.29% is "not a valid rate" -> false failure.
    _, legacy_failures, _ = evaluate_extraction_gate(
        fields, lines, "digital_pdf", po_exists=True, po_supplier_match=True,
        allowed_tax_rates=[Decimal("0.19"), Decimal("0.07")], tax_country="DE")
    assert any("tax rate" in f for f in legacy_failures)
    # With the shared verdict the gate leaves tax to the tax decision: no single-rate failure.
    _, failures, _ = evaluate_extraction_gate(
        fields, lines, "digital_pdf", po_exists=True, po_supplier_match=True,
        allowed_tax_rates=[Decimal("0.19"), Decimal("0.07")], tax_country="DE",
        tax_verdict={"verdict": "pass", "tax_issues": []})
    assert not any("tax rate" in f.lower() for f in failures), failures
    # A verdict where no tax engine ran is not evidence: the single-rate rule still applies.
    _, unchecked, _ = evaluate_extraction_gate(
        fields, lines, "digital_pdf", po_exists=True, po_supplier_match=True,
        allowed_tax_rates=[Decimal("0.19"), Decimal("0.07")], tax_country="DE",
        tax_verdict={"verdict": "not_checked", "tax_issues": []})
    assert any("tax rate" in f for f in unchecked)


def test_correct_multi_rate_invoice_has_no_tax_failure_in_pipeline(tmp_path):
    pdf = tmp_path / "mixed.pdf"
    _mixed_rate_pdf(pdf)
    r = run_invoice_extraction(str(pdf), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    verdict = assess_extracted(r.fields, r.line_items, r.full_text)
    assert verdict["verdict"] == "pass", verdict
    assert not any("tax rate" in f.lower() for f in r.gate_failures), r.gate_failures


def test_wrong_band_is_caught_by_pipeline_gate(tmp_path):
    pdf = tmp_path / "mixed_wrong.pdf"
    _mixed_rate_pdf(pdf, vat_low="9.00")   # 7% of 100.00 is 7.00
    r = run_invoice_extraction(str(pdf), "application/pdf", ocr_option="hybrid", use_llm_fallback=False)
    verdict = assess_extracted(r.fields, r.line_items, r.full_text)
    assert verdict["verdict"] in ("flag", "review"), verdict
    assert r.requires_review
