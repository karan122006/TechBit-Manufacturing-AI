"""One rule decides a document's number format (it used to be decided in five places)."""
import pytest

from app.services.money_locale import document_number_style, money2
from app.services import field_parser, tax_text_parse


@pytest.mark.parametrize("text,style", [
    ("EUR 1,234.56", "standard"),          # English-language EUR invoice: was misread as European
    ("Net amount EUR 3.541,20", "european"),
    ("Total HT 15.006,00", "european"),
    ("Rp 60.000", "european"),             # zero-decimal currency with dot grouping
    ("JPY 51,200", "standard"),
    ("12,50 Kč", "european"),
    ("Subtotal SGD 1,540.00", "standard"),
    ("", "standard"),
])
def test_document_number_style(text, style):
    assert document_number_style(text) == style


def test_single_money2_definition():
    assert field_parser.money2 is money2
    assert "from app.services.money_locale import money2" in open(tax_text_parse.__file__, encoding="utf-8").read()
