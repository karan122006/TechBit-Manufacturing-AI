from decimal import Decimal

from app.services.field_parser import parse_decimal
from app.services.jurisdiction import detect_jurisdiction
from app.services.label_synonyms import contains_label
from app.services.tax_engine import validate_invoice_global


def test_localized_number_formats_and_zero_decimal_values():
    assert parse_decimal("1.234,56") == Decimal("1234.56")
    assert parse_decimal("1 234,56") == Decimal("1234.56")
    assert parse_decimal("1'234.56") == Decimal("1234.56")
    assert parse_decimal("1,234") == Decimal("1234")


def test_multilingual_summary_and_registration_labels():
    assert contains_label("Taxable value: EUR 100", "subtotal")
    assert contains_label("Nettobetrag: EUR 100", "subtotal")
    assert contains_label("Total HT: EUR 100", "subtotal")
    assert contains_label("Amount due: EUR 100", "total")
    assert contains_label("VAT Reg No: DE123456789", "tax_id")
    assert contains_label("GSTIN: 27AAAPL1234C1Z5", "tax_id")
    detected = detect_jurisdiction("Invoice UAE\nTRN: 100123456789003\nVAT 5%")
    assert detected["country"] == "AE"


def test_unreadable_required_amounts_are_review_not_tax_errors():
    result = validate_invoice_global(
        {"subtotal": None, "tax": None, "total": "100.00"},
        [],
        currency="EUR",
        doc_text="Total: EUR 100.00\nVAT 20%",
    )
    assert result["verdict"] == "review"
    assert {issue["type"] for issue in result["issues"]} == {"field_unreadable"}
    assert result["tax_issues"] == []
    assert "could not read subtotal" in result["review_reasons"]
