"""Stage 3 Part A tests — global jurisdiction packs, detector, universal tax checks, MY Stage 2 identity."""
from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.models.org import Organization
from app.services.tax_engine import validate_invoice_global
from app.services.tax_packs import (
    list_packs, load_pack, primary_rate_for_date, valid_rates_for_date, validate_tax_id_format,
)
from app.services.jurisdiction import detect_jurisdiction
from app.services.tax_validation import validate_invoice_tax_and_math

EXPECTED_COUNTRIES = {
    "MY", "SG", "ID", "TH", "VN", "PH", "IN", "AE", "SA", "AU", "NZ", "JP", "CN",
    "GB", "DE", "FR", "NL", "SE", "CZ", "UA", "US", "CA",
}

L = lambda q, p, a, **kw: {"description": kw.pop("description", "Goods item"), "uom": kw.pop("uom", "pieces"), "qty": Decimal(str(q)), "unit_price": Decimal(str(p)), "amount": Decimal(str(a)), **kw}


def test_22_packs_schema_and_official_sources():
    assert set(list_packs()) == EXPECTED_COUNTRIES, f"Packs mismatch: {set(list_packs()) ^ EXPECTED_COUNTRIES}"
    for code in sorted(EXPECTED_COUNTRIES):
        p = load_pack(code)
        assert p["country"] == code
        assert isinstance(p["currency"], str) and len(p["currency"]) == 3
        assert p["tax_names"] and isinstance(p["tax_names"], list)
        assert isinstance(p["price_inclusive_normal"], bool)
        for r in p["rates"]:
            for k in ("rate", "kind", "applies_to", "effective_from", "effective_to"):
                assert k in r, f"{code} rate missing {k}"
            Decimal(str(r["rate"]))
            assert isinstance(r["applies_to"], list) and r["applies_to"]
        assert "split_components" in p and "compound_components" in p
        assert isinstance(p["zero_rated_wording"], list) and p["zero_rated_wording"]
        assert isinstance(p["exempt_wording"], list) and p["exempt_wording"]
        assert isinstance(p["reverse_charge_wording"], list)
        assert isinstance(p["withholding"], dict) and "supported" in p["withholding"]
        assert p["rounding"]["mode"] in ("per_line", "per_total", "per_rate_band")
        re.compile(p["tax_id_regex"])
        assert p["sources"], f"{code} has no official source recorded"
        for s in p["sources"]:
            assert s["url"].startswith("https://") and s["accessed"] == "2026-12-25" and s.get("note") and s.get("authority")
        if not p["arithmetic_only"]:
            # All non-US packs have at least one non-zero valid current rate
            assert valid_rates_for_date(p, date(2026, 12, 25)) != []


def test_effective_date_windows_historical_rates():
    my = load_pack("MY")
    assert Decimal("0.06") in valid_rates_for_date(my, "2017-06-01", supply_kind="goods")
    assert Decimal("0.06") not in valid_rates_for_date(my, "2019-06-01", supply_kind="goods")
    assert Decimal("0.10") in valid_rates_for_date(my, "2019-06-01", supply_kind="goods")
    assert Decimal("0.06") in valid_rates_for_date(my, "2026-06-01", supply_kind="services")

    # SG 7% superseded in 2026 -> old_superseded_rate flag
    r = validate_invoice_global(
        {"subtotal": "1000", "tax": "70", "total": "1070", "currency": "SGD"}, [L(1, 1000, 1000)],
        doc_text="Invoice Singapore\nGST Reg No: 123456789A\nGST 7%: SGD 70.00\nTotal: SGD 1,070.00",
        invoice_date="2026-05-01",
    )
    assert r["verdict"] == "flag"
    assert any(i.get("subtype") == "old_superseded_rate" for i in r["issues"])

    # SA 5% superseded after 2020-07-01
    r_sa = validate_invoice_global(
        {"subtotal": "1000", "tax": "50", "total": "1050", "currency": "SAR"}, [L(1, 1000, 1000)],
        doc_text="Invoice Riyadh Saudi Arabia\nVAT Reg No: 310123456700003\nضريبة القيمة المضافة 5%: SAR 50.00\nTotal: SAR 1,050.00",
        invoice_date="2021-06-01",
    )
    assert r_sa["verdict"] == "flag" and any(i.get("subtype") == "old_superseded_rate" for i in r_sa["issues"])

    # VN 8% cut active until 2026-12-31, statutory 10% from 2027-01-01
    assert primary_rate_for_date(load_pack("VN"), "2026-12-31") == Decimal("0.08")
    assert primary_rate_for_date(load_pack("VN"), "2027-01-01") == Decimal("0.10")

    # CZ 15% superseded after 2023, NL 6% superseded after 2018
    assert Decimal("0.12") in valid_rates_for_date(load_pack("CZ"), "2026-01-01")
    assert Decimal("0.15") not in valid_rates_for_date(load_pack("CZ"), "2026-01-01")
    assert Decimal("0.06") not in valid_rates_for_date(load_pack("NL"), "2020-01-01")


def test_jurisdiction_native_labels_and_confidence_storage():
    cases = [
        ("DE", "Rechnung\nBerlin Deutschland\nMwSt 19%: 19,00 EUR\nNettobetrag: 100,00 EUR"),
        ("FR", "Facture\nParis France\nTVA 20%: 20,00 EUR\nTotal HT: 100,00 EUR"),
        ("NL", "Factuur\nAmsterdam Netherlands\nBTW 21%: 21,00 EUR\nSubtotaal: 100,00 EUR"),
        ("SE", "Faktura\nStockholm Sweden\nMoms 25%: 250,00 SEK\nTotalt: 1250,00 SEK"),
        ("CZ", "Daňový doklad Faktura\nPraha Česká republika\nDPH 21%: 210,00 Kč\nZáklad daně: 1 000,00 Kč"),
        ("UA", "Податкова накладна\nКиїв Україна\nПДВ 20%: 200,00 грн\nУсього: 1 200,00 грн"),
        ("CN", "增值税发票\n上海市 China\n增值税 13%: 130.00 CNY\n价税合计 1130.00"),
        ("JP", "請求書 消費税10%\n東京都 Tokyo Japan\n消費税: 1,000 円\n合計: 11,000 円"),
        ("TH", "ใบกำกับภาษี\nกรุงเทพ Thailand\nภาษีมูลค่าเพิ่ม 7%: 70.00 บาท\nรวมทั้งสิ้น: 1,070.00 บาท"),
    ]
    for expected, txt in cases:
        det = detect_jurisdiction(txt, invoice_date="2026-12-25")
        assert det["country"] == expected and det["is_high_confidence"], f"{expected} got {det}"
        assert 0.5 <= float(det["confidence_decimal"]) <= 0.99
        assert det["evidence"] and all("type" in e and "detail" in e for e in det["evidence"])


def test_unknown_low_confidence_jurisdiction_review_only_never_wrong_tax():
    # Ambiguous EUR with generic VAT label only -> low confidence jurisdiction
    det = detect_jurisdiction("Invoice\nTotal EUR 110.00\nVAT 10.00 EUR\nSubtotal EUR 100.00", currency="EUR")
    assert not det["is_high_confidence"] and det["country"] is None

    # Clean universal arithmetic + ambiguous tax -> review, NOT flag, NOT pass
    r_clean = validate_invoice_global(
        {"subtotal": "100", "tax": "10", "total": "110", "currency": "EUR"}, [L(1, 100, 100)],
        doc_text="Invoice\nSubtotal EUR 100.00\nVAT 10.00 EUR\nTotal EUR 110.00",
    )
    assert r_clean["verdict"] == "review"
    assert "tax regime not verified" in r_clean["review_reasons"]
    assert r_clean["tax_issues"] == [] and not r_clean["tax_regime_verified"]

    # Universal arithmetic error ALSO reported during unknown jurisdiction review (never wrong tax)
    r_bad = validate_invoice_global(
        {"subtotal": "200", "tax": "10", "total": "210", "currency": "EUR"}, [L(1, 100, 100)],
        doc_text="Invoice\nSubtotal EUR 200.00\nVAT 10.00 EUR\nTotal EUR 210.00",
    )
    assert r_bad["verdict"] == "review"
    assert any(i["type"] == "subtotal_mismatch" for i in r_bad["issues"])
    assert not any(i["type"] == "incorrect_tax" for i in r_bad["issues"])


def test_universal_arithmetic_discounts_freight_rounding_and_multi_rates():
    # Discount before tax: 10 items x 10.00 less 10% = 90.00 net, VAT 20% = 18, total 108
    r_disc = validate_invoice_global(
        {"subtotal": "90", "tax": "18", "total": "108", "currency": "GBP"}, [L(10, 10, 90, discount_pct="10")],
        doc_text="Invoice London United Kingdom\nVAT Reg: GB123456789\nSubtotal: GBP 90.00\nVAT 20%: GBP 18.00\nTotal: GBP 108.00",
        invoice_date="2026-12-10",
    )
    assert r_disc["verdict"] == "pass", r_disc["issues"]

    # Per-line vs per-total rounding (DE per_line -> 3 x 1.01 at 19% -> 3 x 0.19 = 0.57; per-total would give 0.58)
    lines = [L(1, "1.01", "1.01"), L(1, "1.01", "1.01"), L(1, "1.01", "1.01")]
    r_pl = validate_invoice_global(
        {"subtotal": "3.03", "tax": "0.57", "total": "3.60", "currency": "EUR"}, lines,
        pack_code="DE", doc_text="Invoice\nMwSt 19%: EUR 0.57\nTotal: EUR 3.60", invoice_date="2026-12-10",
    )
    assert r_pl["verdict"] == "pass", r_pl["issues"]

    # DE multi-rate 19% + 7% + 0%
    txt_de = (
        "Rechnung Deutschland Berlin\nUSt-IdNr: DE123456789\nNettobetrag: EUR 170.00\n"
        "MwSt 19% on base 100.00: EUR 19.00\nMwSt 7% on base 50.00: EUR 3.50\nMwSt 0% on base 20.00: EUR 0.00\n"
        "Rechnungsbetrag: EUR 192.50"
    )
    ls_de = [L(1, 100, 100, tax_rate="0.19"), L(1, 50, 50, tax_rate="0.07"), L(1, 20, 20, tax_rate="0.0")]
    r_de = validate_invoice_global({"subtotal": "170", "tax": "22.50", "total": "192.50", "currency": "EUR"}, ls_de, doc_text=txt_de, invoice_date="2026-12-10")
    assert r_de["verdict"] == "pass", r_de["issues"]

    r_de_bad = validate_invoice_global({"subtotal": "170", "tax": "25.50", "total": "195.50", "currency": "EUR"}, ls_de, doc_text=txt_de.replace("192.50", "195.50").replace("19.00", "22.00"), invoice_date="2026-12-10")
    assert r_de_bad["verdict"] == "flag"

    # JP 10% + 8%
    r_jp = validate_invoice_global(
        {"subtotal": "1800", "tax": "164", "total": "1964", "currency": "JPY"},
        [L(1, 1000, 1000, tax_rate="0.10"), L(1, 800, 800, tax_rate="0.08")],
        doc_text="請求書 日本 Tokyo Japan\n消費税(10%): JPY 100\n消費税(8%): JPY 64\nTotal: JPY 1964", invoice_date="2026-12-10",
    )
    assert r_jp["verdict"] == "pass", r_jp["issues"]


def test_split_compound_zero_exempt_reverse_charge_withholding():
    # IN CGST+SGST vs IGST
    base_in = f"GSTIN: 27AAAPL1234C1Z5\nIndia Mumbai\nSubtotal: INR 1,000.00\n"
    assert validate_invoice_global({"subtotal": "1000", "tax": "180", "total": "1180", "currency": "INR"}, [L(10, 100, 1000)], doc_text=base_in + "CGST 9%: INR 90.00\nSGST 9%: INR 90.00\nTotal: INR 1,180.00", invoice_date="2026-12-10")["verdict"] == "pass"
    assert validate_invoice_global({"subtotal": "1000", "tax": "180", "total": "1180", "currency": "INR"}, [L(10, 100, 1000)], doc_text=base_in + "IGST 18%: INR 180.00\nTotal: INR 1,180.00", invoice_date="2026-12-10")["verdict"] == "pass"
    r_in_bad = validate_invoice_global({"subtotal": "1000", "tax": "190", "total": "1190", "currency": "INR"}, [L(10, 100, 1000)], doc_text=base_in + "CGST 9%: INR 100.00\nSGST 9%: INR 90.00\nTotal: INR 1,190.00", invoice_date="2026-12-10")
    assert r_in_bad["verdict"] == "flag"

    # CA GST+QST (QST on pre-GST selling price per Revenu Quebec) vs wrongly compounding QST on GST-included amount
    txt_qc = "Invoice Quebec Canada\nGST/HST No: 123456789RT0001\nGST 5%: CAD 50.00\nQST 9.975%: CAD 99.75\nSubtotal: CAD 1,000.00\nTotal: CAD 1,149.75"
    assert validate_invoice_global({"subtotal": "1000", "tax": "149.75", "total": "1149.75", "currency": "CAD"}, [L(10, 100, 1000)], doc_text=txt_qc, invoice_date="2026-12-10")["verdict"] == "pass"
    txt_qc_comp = txt_qc.replace("99.75", "104.71").replace("1,149.75", "1,154.71")
    r_qc_c = validate_invoice_global({"subtotal": "1000", "tax": "154.71", "total": "1154.71", "currency": "CAD"}, [L(10, 100, 1000)], doc_text=txt_qc_comp, invoice_date="2026-12-10")
    assert r_qc_c["verdict"] == "flag"

    # Zero-rated & exempt clean (GB)
    for phrase in ("Zero-rated supply", "VAT exempt"):
        txt_z = f"Invoice London United Kingdom\nVAT Reg: GB123456789\n{phrase}\nSubtotal: GBP 100.00\nVAT 0%: GBP 0.00\nTotal: GBP 100.00"
        r_z = validate_invoice_global({"subtotal": "100", "tax": "0", "total": "100", "currency": "GBP"}, [L(1, 100, 100)], doc_text=txt_z, invoice_date="2026-12-10")
        assert r_z["verdict"] == "pass", f"{phrase}: {r_z['issues']}"

    # Reverse charge EU clean & reverse charge wrongly charged
    txt_rc = "Rechnung Berlin Deutschland\nUSt-IdNr: DE123456789\nReverse charge — tax to be accounted for by recipient\nSubtotal: EUR 1,000.00\nVAT 0%: EUR 0.00\nRechnungsbetrag: EUR 1,000.00"
    assert validate_invoice_global({"subtotal": "1000", "tax": "0", "total": "1000", "currency": "EUR"}, [L(1, 1000, 1000)], doc_text=txt_rc, invoice_date="2026-12-10")["verdict"] == "pass"
    r_rc_bad = validate_invoice_global({"subtotal": "1000", "tax": "190", "total": "1190", "currency": "EUR"}, [L(1, 1000, 1000)], doc_text=txt_rc.replace("0%: EUR 0.00", "19%: EUR 190.00").replace("1,000.00", "1,190.00", 1), invoice_date="2026-12-10")
    assert r_rc_bad["verdict"] == "flag"

    # Withholding deducted PH & MY
    txt_ph = "Invoice Manila Philippines\nTIN: 123456789-00000\nSubtotal: PHP 10,000.00\nVAT 12%: PHP 1,200.00\nWithholding VAT 5%: PHP 500.00\nTotal: PHP 10,700.00"
    r_ph = validate_invoice_global({"subtotal": "10000", "tax": "1200", "total": "10700", "currency": "PHP"}, [L(10, 1000, 10000)], doc_text=txt_ph, invoice_date="2026-12-10")
    assert r_ph["verdict"] == "pass", r_ph["issues"]
    # Total forgot to deduct withholding -> flag
    r_ph_bad = validate_invoice_global({"subtotal": "10000", "tax": "1200", "total": "11200", "currency": "PHP"}, [L(10, 1000, 10000)], doc_text=txt_ph.replace("10,700.00", "11,200.00"), invoice_date="2026-12-10")
    assert r_ph_bad["verdict"] == "flag" and any(i["type"] == "total_mismatch" for i in r_ph_bad["issues"])


def test_tax_inclusive_backcalc_and_confusion_error():
    # AU tax-inclusive clean: gross 110.00, GST = 1/11 = 10.00
    txt_au = "Invoice Sydney Australia\nABN: 12 345 678 901\nPrices include GST\nGST 10%: AUD 10.00\nTotal: AUD 110.00"
    assert validate_invoice_global({"subtotal": "110", "tax": "10", "total": "110", "currency": "AUD"}, [L(1, 110, 110)], doc_text=txt_au, invoice_date="2026-12-10")["verdict"] == "pass"

    # Inclusive/exclusive confusion: treated inclusive 110 as exclusive -> tax 11 instead of 10
    r_conf = validate_invoice_global({"subtotal": "110", "tax": "11", "total": "110", "currency": "AUD"}, [L(1, 110, 110)], doc_text=txt_au.replace("10.00", "11.00"), invoice_date="2026-12-10")
    assert r_conf["verdict"] == "flag"

    # NZ inclusive & GB retail inclusive
    txt_nz = "Invoice Auckland New Zealand\nIRD No: 123456789\nGST inclusive\nGST 15%: NZD 15.00\nTotal: NZD 115.00"
    assert validate_invoice_global({"subtotal": "115", "tax": "15", "total": "115", "currency": "NZD"}, [L(1, 115, 115)], doc_text=txt_nz, invoice_date="2026-12-10")["verdict"] == "pass"


def test_missing_tax_taxid_wrong_format_currency_and_credit_note():
    # Missing tax on taxable supply (DE 19% rate printed but 0 tax charged, no exempt/RC wording)
    r_miss = validate_invoice_global(
        {"subtotal": "1000", "tax": "0", "total": "1000", "currency": "EUR"}, [L(1, 1000, 1000)],
        doc_text="Rechnung Berlin Deutschland\nUSt-IdNr: DE123456789\nNettobetrag: EUR 1,000.00\nMwSt 19%: EUR 0.00\nRechnungsbetrag: EUR 1,000.00",
        invoice_date="2026-12-10",
    )
    assert r_miss["verdict"] == "flag"
    assert any(i.get("subtype") == "missing_tax_on_taxable_supply" for i in r_miss["issues"])

    # Tax ID in wrong format (GB expects 9 digits / GB+digits, gets BAD12345)
    r_tid = validate_invoice_global(
        {"subtotal": "100", "tax": "20", "total": "120", "currency": "GBP"}, [L(1, 100, 100)],
        doc_text="Invoice London United Kingdom\nTax ID: BAD12345\nVAT 20%: GBP 20.00\nTotal: GBP 120.00",
        invoice_date="2026-12-10",
    )
    assert r_tid["verdict"] == "flag" and any(i["type"] == "tax_id_format_invalid" for i in r_tid["issues"])

    # Tax ID valid check passes official-format IDs across countries
    for code, tid in [("IN", "27AAAPL1234C1Z5"), ("JP", "T1234567890123"), ("DE", "DE123456789"), ("MY", "W10-1808-12345678"), ("CA", "123456789RT0001")]:
        assert validate_tax_id_format(load_pack(code), tid), f"{code} should accept {tid}"

    # Foreign currency DE invoice in EUR & mixed USD invoice VAT shown in EUR (documented FX) & unexplained mismatch
    r_fc = validate_invoice_global(
        {"subtotal": "1100", "tax": "209", "total": "1309", "currency": "USD"}, [L(1, 1100, 1100)],
        doc_text="Rechnung Berlin Deutschland Germany\nUSt-IdNr: DE123456789\nCurrency: USD\nSubtotal (USD): 1,100.00\nVAT 19% on base 1000.00: EUR 190.00\nExchange rate EUR/USD 1.10 -> USD tax equivalent 209.00\nTotal (USD): 1,309.00",
        invoice_date="2026-12-10",
    )
    assert r_fc["verdict"] == "pass", r_fc["issues"]

    r_cur_bad = validate_invoice_global(
        {"subtotal": "100", "tax": "19", "total": "119", "currency": "USD"}, [L(1, 100, 100)],
        doc_text="Invoice Berlin Deutschland\nDE123456789\nSubtotal: EUR 100.00\nMwSt 19%: EUR 19.00\nTotal: EUR 119.00",
        invoice_date="2026-12-10",
    )
    assert r_cur_bad["verdict"] == "flag" and any(i["type"] == "currency_mismatch" for i in r_cur_bad["issues"])

    # Credit note negative amounts (DE)
    r_cn = validate_invoice_global(
        {"subtotal": "-1000", "tax": "-190", "total": "-1190", "currency": "EUR"},
        [L(-10, 100, -1000, description="Returned goods")],
        doc_text="Gutschrift Credit Note Berlin Deutschland\nUSt-IdNr: DE123456789\nNettobetrag: EUR -1,000.00\nMwSt 19%: EUR -190.00\nRechnungsbetrag: EUR -1,190.00",
        invoice_date="2026-12-10",
    )
    assert r_cn["verdict"] == "pass", r_cn["issues"]


def test_my_stage2_equivalence_through_my_pack_and_storage_in_db(tmp_path):
    # Battery comparing Stage 2 legacy validate_invoice_tax_and_math (MY pack-driven) vs global engine on MY
    cases = [
        ("goods 10% clean", "1000", "100", "1100", "0.10", [L(10, 100, 1000, description="Brake Pad", uom="pieces")], "SST 10%: RM 100.00", "pass"),
        ("goods 5% clean", "1000", "50", "1050", "0.05", [L(10, 100, 1000, description="Material", uom="kg")], "SST 5%: RM 50.00", "pass"),
        ("goods 6% service tax error", "1000", "60", "1060", "0.06", [L(10, 100, 1000, description="Widget", uom="pieces")], "SST 6%: RM 60.00", "flag"),
        ("service 6% clean", "1000", "60", "1060", "0.06", [L(10, 100, 1000, description="Maintenance Service", uom="hours")], "Service Tax 6%: RM 60.00", "pass"),
        ("service 8% clean", "1000", "80", "1080", "0.08", [L(10, 100, 1000, description="Consulting Service", uom="hours")], "Service Tax 8%: RM 80.00", "pass"),
        ("SST 6% RM 0 error", "1000", "0", "1000", "0.06", [L(10, 100, 1000, description="Maintenance Service", uom="hours")], "SST 6%: RM 0.00", "flag"),
        ("printed 10% tax 60 disagreement", "1000", "60", "1060", "0.10", [L(10, 100, 1000, description="Bolt", uom="pieces")], "SST 10%: RM 60.00", "flag"),
        ("subtotal mismatch", "900", "100", "1000", "0.10", [L(10, 100, 1000, description="Bolt", uom="pieces")], "SST 10%: RM 100.00", "flag"),
        ("total mismatch", "1000", "100", "1050", "0.10", [L(10, 100, 1000, description="Bolt", uom="pieces")], "SST 10%: RM 100.00", "flag"),
    ]
    for name, sub, tax, tot, tr, ls, tax_line, exp_v in cases:
        leg = validate_invoice_tax_and_math({"subtotal": Decimal(sub), "tax": Decimal(tax), "total": Decimal(tot), "tax_rate": Decimal(tr)}, ls, doc_text=tax_line)
        leg_pass = leg["valid"] and not any(i["type"] == "incorrect_tax" for i in leg["issues"])
        g = validate_invoice_global(
            {"subtotal": sub, "tax": tax, "total": tot, "tax_rate": tr, "currency": "MYR"}, ls,
            doc_text=f"Sinar Elektronik Sdn Bhd Malaysia\nSubtotal: RM {sub}\n{tax_line}\nTotal: RM {tot}", invoice_date="2026-12-10",
        )
        g_pass = g["verdict"] == "pass"
        assert leg_pass == g_pass == (exp_v == "pass"), f"{name}: legacy={leg_pass} global={g_pass} expected={exp_v} issues={g['issues']}"

    # Ingestion into temp DB stores jurisdiction + evidence + pack validation on MY & non-MY invoices
    engine = create_engine(f"sqlite:///{tmp_path / 'my.db'}", connect_args={"check_same_thread": False})
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    from reportlab.pdfgen import canvas
    from app.services.documents import save_uploaded_file, create_invoice_from_document
    import app.services.documents as docs_svc

    def _pdf(lines):
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        y = 790
        for ln in lines:
            c.drawString(40, y, ln)
            y -= 20
        c.save()
        return buf.getvalue()

    orig_ud = docs_svc.get_uploads_dir
    def _tmp_ud(oid):
        d = tmp_path / "up" / str(oid)
        d.mkdir(parents=True, exist_ok=True)
        return d
    docs_svc.get_uploads_dir = _tmp_ud
    try:
        db = S()
        org = Organization(slug=f"my3-{uuid4().hex[:6]}", name="MY Stage3 Org")
        db.add(org)
        db.commit()

        # German 19% VAT invoice -> should NOT be flagged incorrect_tax under Malaysian rules!
        de_pdf = _pdf([
            "Berliner Handel GmbH", "Rechnung Berlin Deutschland", "USt-IdNr: DE123456789",
            "Invoice No: DE-2026-001", "Date: 2026-12-10", "Rechnungsdatum: 10.12.2026",
            "Description Qty UOM Unit Price Amount",
            "Widget 10 pieces 100.00 1000.00",
            "Nettobetrag: EUR 1,000.00", "MwSt 19%: EUR 190.00", "Rechnungsbetrag: EUR 1,190.00",
        ])
        doc_de = save_uploaded_file(db, org.id, "de_test.pdf", "application/pdf", de_pdf)
        inv_de = create_invoice_from_document(db=db, org_id=org.id, document_id=doc_de.id, use_llm_fallback=False)
        exs_de = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv_de.id, ExceptionRecord.type == "incorrect_tax").all()
        assert exs_de == [], f"German 19% VAT invoice falsely failed MY tax rule: {[(e.type, e.reason) for e in exs_de]}"
        assert inv_de.currency == "EUR"
        assert inv_de.tax_country == "DE"
        assert inv_de.jurisdiction_confidence is not None and float(inv_de.jurisdiction_confidence) >= 0.5
        assert inv_de.jurisdiction_evidence and "DE" in inv_de.jurisdiction_evidence

        # Unknown jurisdiction document -> sent to review with 'tax regime not verified', NOT incorrect_tax
        unk_pdf = _pdf([
            "Generic Supplier LLC", "Invoice No: UNK-100", "Date: 2026-12-10",
            "Description Qty UOM Unit Price Amount",
            "Item 1 pieces 100.00 100.00",
            "Subtotal: 100.00", "Tax: 10.00", "Total: 110.00",
        ])
        doc_unk = save_uploaded_file(db, org.id, "unk_test.pdf", "application/pdf", unk_pdf)
        inv_unk = create_invoice_from_document(db=db, org_id=org.id, document_id=doc_unk.id, use_llm_fallback=False)
        exs_unk = db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == inv_unk.id).all()
        assert not any(e.type == "incorrect_tax" for e in exs_unk), f"Unknown regime failed as wrong tax: {[e.reason for e in exs_unk]}"
        assert inv_unk.status in ("extraction_review", "exception"), f"Unknown regime not sent to review: {inv_unk.status}"
        assert inv_unk.status not in ("awaiting_approval", "approved", "paid")
        assert any("tax regime not verified" in (e.reason or "") and e.status not in ("resolved", "rejected") for e in exs_unk)
        db.close()
    finally:
        docs_svc.get_uploads_dir = orig_ud
    engine.dispose()
