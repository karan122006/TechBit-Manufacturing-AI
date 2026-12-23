"""Money formatting for API responses — money is returned as strings, never floats."""
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def money_str(value: Any) -> str | None:
    if value is None:
        return None
    d = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{d:.2f}"
