"""E1: phone, account and reference numbers and dates are never read as the invoice total.

Built from what OCR printed on the Czech open benchmark invoices (diacritics dropped), where the
total used to come out as the phone number (051288900) or the print date (10.02.2026 -> 10022026).
"""
from __future__ import annotations

from decimal import Decimal

from app.services.document_blocks import DocumentRead, TextBlock
from app.services.field_parser import looks_like_identifier_number, parse_header_fields_deterministic


def _doc(lines: list[str]) -> DocumentRead:
    return DocumentRead(
        blocks=[TextBlock(text=t, page=1, bbox=[10, 20 * i, 500, 20 * i + 15], page_size=[600, 900], conf=0.95)
                for i, t in enumerate(lines)],
        source_type="image_ocr",
    )


def test_identifier_shapes():
    for t in ("051288900", "10.02.2026", "14. 10. 2024", "8153304599/2010", "2025003140", "CZ582010000008153304599"[2:]):
        assert looks_like_identifier_number(t), t
    for t in ("1 032 790,12", "207 492,20", "5972,00", "12345", "1,234.50", "1.500.000"):
        assert not looks_like_identifier_number(t), t


def test_czech_total_label_without_diacritics():
    fields, _ = parse_header_fields_deterministic(_doc([
        "faktura 2025-003140", "var. symbol: 2025003140",
        "bankovni spojeni: 632162-8153304599/2010",
        "Korkova nastenka 19 9411,00 12% 178809,00",
        "celková ástka (K): 207 492,20",
        "Vystavil: S. Lopatencova Telefon: 051288900",
    ]))
    assert fields["total"].value == Decimal("207492.20")


def test_last_resort_skips_phone_and_print_date():
    fields, _ = parse_header_fields_deterministic(_doc([
        "Faktura 2026 008512", "Karimatka 15 9048,00 152006,40", "Spacak 23 5830,00 150180,80",
        "Telefon: 051288900", "Strana 1 z 1 Tisk: 10.02.2026",
    ]))
    assert fields.get("total") is None or fields["total"].value not in (Decimal("51288900"), Decimal("10022026"))
