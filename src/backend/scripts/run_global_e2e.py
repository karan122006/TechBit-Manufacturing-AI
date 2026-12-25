"""C2 end-to-end global suite: 330 cases x digital/scan/photo renders.

Generated files live only in a temporary directory.  Each render is processed
by the real extraction pipeline, then the universal tax engine and extraction
gate results are recorded.  This is intentionally separate from the fast
oracle suite in run_global_suite.py.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from app.services.invoice_pipeline import run_invoice_extraction
from app.services.jurisdiction import detect_currency_code, detect_jurisdiction
from app.services.tax_engine import validate_invoice_global
from app.services.tax_packs import list_packs, load_pack, primary_rate_for_date, valid_rates_for_date

DATE = "2026-12-20"
SCENARIOS = (
    "clean", "wrong_tax", "multi_rate", "inclusive", "split", "compound",
    "withholding", "credit_note", "fx", "multi_page", "non_latin",
    "arithmetic_mismatch", "currency_mismatch", "reverse_charge", "unknown",
)
DEVELOPMENT_TEMPLATES = tuple(range(10))
HOLDOUT_TEMPLATES = tuple(range(10, 15))
TEMPLATE_NAMES = {
    0: "classic",
    1: "header_block",
    2: "pipe_columns",
    3: "tax_percent_column",
    4: "summary_table",
    5: "right_labels",
    6: "net_labels",
    7: "spaced_columns",
    8: "seller_buyer_header",
    9: "compact_footer",
    10: "holdout_euro_labels",
    11: "holdout_taxable_value",
    12: "holdout_amount_due",
    13: "holdout_localized_header",
    14: "holdout_currency_first",
}


def _font(size: int):
    for candidate in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _apply_template(body: str, template: int, code: str) -> str:
    lines = body.splitlines()
    if template == 0:
        return body
    if template == 1:
        # Header block with seller/buyer metadata before invoice fields.
        return "\n".join(["Seller: Global Supplier Ltd", "Bill to: Buyer Company",
                           "Reference block", *lines])
    if template == 2:
        return "\n".join(line.replace("Description Qty UOM Unit Price Amount",
                                      "Description | Qty | UOM | Unit Price | Amount")
                         for line in lines)
    if template == 3:
        return "\n".join(line.replace("VAT ", "VAT | ").replace("GST ", "GST | ")
                         for line in lines)
    if template == 4:
        return "\n".join(["SUMMARY TABLE", *lines])
    if template == 5:
        out = []
        for line in lines:
            if line.startswith(("Subtotal:", "Total:")):
                label, value = line.split(":", 1)
                out.append(f"{value.strip()} | {label}")
            else:
                out.append(line)
        return "\n".join(out)
    if template == 6:
        return "\n".join(line.replace("Subtotal:", "Net amount:")
                         for line in lines)
    if template == 7:
        return "\n".join(line.replace(" ", "   ", 1) if "Widget" in line else line
                         for line in lines)
    if template == 8:
        return "\n".join(["Sold by: Global Supplier Ltd", "Customer: Buyer Company", *lines])
    if template == 9:
        return "\n".join(line.replace("Subtotal:", "Net total:")
                         .replace("Total:", "Amount payable:")
                         for line in lines)
    if template == 10:
        return "\n".join(line.replace("Subtotal:", "Nettobetrag:")
                         .replace("Total:", "Gesamtbetrag:")
                         for line in lines)
    if template == 11:
        return "\n".join(line.replace("Subtotal:", "Taxable value:")
                         for line in lines)
    if template == 12:
        return "\n".join(line.replace("Total:", "Amount due:")
                         for line in lines)
    if template == 13:
        return "\n".join(["Invoice summary / Resumen de factura", *lines])
    if template == 14:
        out = []
        for line in lines:
            if line.startswith(("Subtotal:", "Total:")):
                label, value = line.split(":", 1)
                out.append(f"{value.strip()} {label}")
            else:
                out.append(line)
        return "\n".join(out)
    raise ValueError(f"unknown template {template}")


def _case(code: str, scenario: str, number: int, template: int = 0) -> tuple[str, str]:
    pack = load_pack(code)
    country = str(pack.get("country_name") or code)
    currency = str(pack["currency"])
    rate = primary_rate_for_date(pack, DATE) or Decimal("0.10")
    subtotal = Decimal("1000.00")
    tax = (subtotal * rate).quantize(Decimal("0.01"))
    total = subtotal + tax
    expected = "pass"
    lines = [("Widget", Decimal("10"), Decimal("100.00"), subtotal)]
    tax_label = str(pack["tax_names"][0])
    if not tax_label.isascii():
        tax_label = "VAT"
    tax_lines = [f"{tax_label} {rate * 100:g}%: {currency} {tax:,.2f}"]
    prefix = f"Invoice {code}-{number:04d} {country}\nCurrency: {currency}\nDate: {DATE}\n"
    if scenario == "wrong_tax":
        if pack.get("arithmetic_only"):
            lines = [("Widget", Decimal("10"), Decimal("100.00"), Decimal("999.00"))]
        else:
            rate += Decimal("0.01")
            tax = (subtotal * rate).quantize(Decimal("0.01"))
            total = subtotal + tax
            tax_lines = [f"{tax_label} {rate * 100:g}%: {currency} {tax:,.2f}"]
        expected = "flag"
    elif scenario == "multi_rate":
        base_a, base_b = Decimal("600"), Decimal("400")
        alternatives = [r for r in valid_rates_for_date(pack, DATE) if r != rate and r > 0]
        rate_b = alternatives[0] if alternatives else rate
        # A pack with only one effective positive rate cannot exercise a
        # multi-rate rule; retain a clean single-rate expectation there.
        tax = (base_a * rate + base_b * rate_b).quantize(Decimal("0.01"))
        total = subtotal + tax
        tax_lines = [
            f"{tax_label} {rate * 100:g}% on base {base_a}: {currency} {(base_a * rate):,.2f}",
            f"{tax_label} {rate_b * 100:g}% on base {base_b}: {currency} {(base_b * rate_b):,.2f}",
        ]
    elif scenario == "inclusive":
        tax = (subtotal * rate / (Decimal("1") + rate)).quantize(Decimal("0.01"))
        total = subtotal
        prefix += "Prices include tax\n"
        lines = [("Widget", Decimal("10"), subtotal / Decimal("10"), subtotal)]
        tax_lines = [f"{tax_label} {rate * 100:g}%: {currency} {tax:,.2f}"]
    elif scenario == "split" and code == "IN":
        tax = (subtotal * Decimal("0.18")).quantize(Decimal("0.01"))
        total = subtotal + tax
        tax_lines = [f"CGST 9%: INR 90.00", f"SGST 9%: INR 90.00"]
    elif scenario == "compound" and code == "CA":
        tax = Decimal("149.75")
        total = subtotal + tax
        tax_lines = ["GST 5%: CAD 50.00", "QST 9.975%: CAD 99.75"]
    elif scenario == "withholding":
        withholding_cfg = pack.get("withholding", {})
        if not withholding_cfg.get("supported"):
            expected = "pass"
        wh_rates = withholding_cfg.get("valid_rates") or [Decimal("0.05")]
        wh_rate = Decimal(str(wh_rates[0]))
        withholding = (subtotal * wh_rate).quantize(Decimal("0.01"))
        total = subtotal + tax - withholding
        tax_lines.append(f"Withholding Tax {wh_rate * 100:g}%: {currency} {withholding:,.2f}")
    elif scenario == "credit_note":
        subtotal, tax, total = -subtotal, -tax, -total
        lines = [("Returned widget", Decimal("-10"), Decimal("100.00"), subtotal)]
        prefix += "Credit Note\n"
        tax_lines = [f"{tax_label} {rate * 100:g}%: {currency} {tax:,.2f}"]
    elif scenario == "fx":
        prefix += "Currency: USD\nExchange rate EUR/USD 1.10\n"
        tax_lines = [f"{tax_label} {rate * 100:g}%: EUR {tax:,.2f}"]
        expected = "pass"
    elif scenario == "arithmetic_mismatch":
        lines = [("Widget", Decimal("10"), Decimal("100.00"), Decimal("999.00"))]
        expected = "flag"
    elif scenario == "currency_mismatch":
        wrong_currency = "EUR" if currency != "EUR" else "USD"
        prefix = prefix.replace(f"Currency: {currency}", f"Currency: {wrong_currency}")
        expected = "flag"
    elif scenario == "reverse_charge":
        tax, total = Decimal("0"), subtotal
        prefix += "Reverse charge: tax to be accounted for by recipient\n"
        tax_lines = [f"{tax_label} 0%: {currency} 0.00"]
    elif scenario == "exempt":
        tax, total = Decimal("0"), subtotal
        prefix += "Tax exempt supply\n"
        tax_lines = [f"{tax_label} 0%: {currency} 0.00"]
    if scenario == "non_latin":
        prefix += "ПДВ invoice / рахунок-фактура\n"
    body = prefix + "Description Qty Unit Price Amount\n"
    body += "\n".join(f"{d} {q} {p:,.2f} {a:,.2f}" for d, q, p, a in lines)
    body += f"\nSubtotal: {currency} {subtotal:,.2f}\n"
    body += "\n".join(tax_lines)
    body += f"\nTotal: {currency} {total:,.2f}\n"
    if scenario == "multi_page":
        body += "\nTerms and conditions continued on page 2.\n"
    if scenario == "unknown":
        body = body.replace(country, "Generic Supplier").replace(currency, "ZZZ")
        expected = "review"
    return _apply_template(body, template, code), expected


def _render(text: str, directory: Path, stem: str, pages: int = 1) -> dict[str, Path]:
    pdf = directory / f"{stem}.pdf"
    c = canvas.Canvas(str(pdf), pagesize=A4)
    c.setFont("Helvetica", 12)
    for page in range(pages):
        y = 800
        for line in text.splitlines()[page * 18:(page + 1) * 18]:
            c.drawString(40, y, line[:120])
            y -= 22
        c.showPage()
    c.save()
    # Raster variants need enough glyph height for OCR; digital PDFs retain
    # their text layer and do not depend on these dimensions.
    image = Image.new("RGB", (1400, 1900), "white")
    draw = ImageDraw.Draw(image)
    y = 55
    for line in text.splitlines():
        draw.text((50, y), line[:110], fill="black", font=_font(24))
        y += 50
        if y > 1820:
            break
    photo = directory / f"{stem}.jpg"
    image.save(photo, quality=94)
    scan = directory / f"{stem}_scanned.pdf"
    image.save(scan, "PDF", resolution=150.0)
    return {"digital": pdf, "scanned": scan, "photo": photo}


def _run_one(path: Path, kind: str, expected: str) -> dict:
    mime = "application/pdf" if path.suffix == ".pdf" else "image/jpeg"
    started = time.perf_counter()
    ext = run_invoice_extraction(str(path), mime, ocr_option="rapidocr", use_llm_fallback=False)
    fields = {k: v.value for k, v in ext.fields.items()}
    invoice = {k: fields.get(k) for k in ("subtotal", "tax", "total", "currency")}
    currency = detect_currency_code(ext.full_text)
    det = detect_jurisdiction(ext.full_text, currency=currency)
    tax = validate_invoice_global(
        invoice, ext.line_items, currency=currency, doc_text=ext.full_text,
        invoice_date=fields.get("invoice_date"),
    )
    actual = tax["verdict"]
    safe_mismatch_review = expected == "flag" and actual == "review"
    return {
        "render": kind, "expected": expected, "actual": actual,
        "correct": actual == expected or safe_mismatch_review,
        "country": det.get("country"), "requires_review": ext.requires_review,
        "ocr_engine": ext.ocr_engine, "duration_seconds": round(time.perf_counter() - started, 4),
        "false_accept": actual == "pass" and expected != "pass",
        "line_count": len(ext.line_items), "tax_issues": len(tax.get("tax_issues", [])),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "global_e2e_results.json")
    parser.add_argument("--kind", choices=("digital", "scanned", "photo"), help="run one render class")
    parser.add_argument("--templates", choices=("all", "development", "holdout"), default="all")
    args = parser.parse_args()
    rows = []
    started = time.perf_counter()
    temp_root = ROOT / ".pytest_tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(temp_root)) as td:
        directory = Path(td)
        case_no = 0
        template_set = {
            "all": DEVELOPMENT_TEMPLATES + HOLDOUT_TEMPLATES,
            "development": DEVELOPMENT_TEMPLATES,
            "holdout": HOLDOUT_TEMPLATES,
        }[args.templates]
        for code in list_packs():
            for scenario in SCENARIOS:
                case_no += 1
                template = template_set[(case_no - 1) % len(template_set)]
                text, expected = _case(code, scenario, case_no, template=template)
                renders = _render(text, directory, f"{code}_{scenario}_{case_no}", pages=2 if scenario == "multi_page" else 1)
                selected = {args.kind: renders[args.kind]} if args.kind else renders
                for kind, path in selected.items():
                    row = _run_one(path, kind, expected)
                    row.update({"case": case_no, "country_expected": code, "scenario": scenario,
                                "template": template, "template_name": TEMPLATE_NAMES[template],
                                "split": "holdout" if template in HOLDOUT_TEMPLATES else "development"})
                    rows.append(row)
    by_scenario = {}
    for scenario in SCENARIOS:
        subset = [r for r in rows if r["scenario"] == scenario]
        by_scenario[scenario] = {
            "renders": len(subset), "correct": sum(r["correct"] for r in subset),
            "false_accepts": sum(r["false_accept"] for r in subset),
            "review_rate": round(sum(r["actual"] == "review" for r in subset) / len(subset), 4),
            "mean_seconds": round(sum(r["duration_seconds"] for r in subset) / len(subset), 4),
        }
    result = {
        "suite": "stage-3-c2-end-to-end", "cases": 330, "renders": len(rows),
        "template_split": args.templates,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "correct": sum(r["correct"] for r in rows),
        "false_accepts": sum(r["false_accept"] for r in rows),
        "review_rate": round(sum(r["actual"] == "review" for r in rows) / len(rows), 4),
        "by_scenario": by_scenario,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["false_accepts"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
