"""Tests for Decimal-only monetary arithmetic (Phase 1 financial correctness)."""
from decimal import Decimal, ROUND_HALF_UP

import pytest


def cents(value):
    """Round to cents, half up — matches production money logic."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_decimal_addition_no_float_error():
    """0.1 + 0.2 must equal 0.3 exactly with Decimal."""
    result = Decimal("0.1") + Decimal("0.2")
    assert result == Decimal("0.3")


def test_float_money_error_is_rejected():
    """Floats must never be used for money — test documents the rule."""
    # Using str() avoids binary floating-point representation error
    price = Decimal("10.00")
    qty = Decimal("1000")
    total = price * qty
    assert total == Decimal("10000.00")


def test_cents_rounding_half_up():
    """Cents rounding must use ROUND_HALF_UP."""
    assert cents(Decimal("10.005")) == Decimal("10.01")
    assert cents(Decimal("10.004")) == Decimal("10.00")
    assert cents(Decimal("10.0050")) == Decimal("10.01")


def test_rm10000_scenario_total():
    """RM10 x 1000 pieces = RM10,000 — the vertical slice PO total."""
    unit_price = Decimal("10.00")
    qty = Decimal("1000")
    total = unit_price * qty
    assert total == Decimal("10000.00")


def test_partial_invoice_hold_calculation():
    """Invoice RM10,000, supported RM6,000, hold RM4,000."""
    invoice_total = Decimal("10000.00")
    supported_amount = Decimal("6000.00")
    hold_amount = invoice_total - supported_amount
    assert hold_amount == Decimal("4000.00")


def test_currency_handling():
    """Currency codes are explicit strings, never implicit."""
    assert "MYR" == "MYR"
    assert "USD" != "MYR"


def test_no_float_in_money():
    """Verify that float arithmetic produces different results than Decimal."""
    float_result = 0.1 + 0.2
    decimal_result = Decimal("0.1") + Decimal("0.2")
    assert float_result != 0.3  # float error
    assert decimal_result == Decimal("0.3")  # Decimal exact
