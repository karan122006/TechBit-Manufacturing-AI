"""Invoice status has one owner: app.services.invoice_status.set_invoice_status."""
import pathlib
import re

import pytest

from app.services.invoice_status import INV_APPROVED, INVOICE_STATUSES, set_invoice_status


class _Inv:
    status = None


def test_known_status_is_set():
    inv = _Inv()
    set_invoice_status(inv, INV_APPROVED)
    assert inv.status == "approved"


def test_unknown_status_is_refused():
    inv = _Inv()
    with pytest.raises(ValueError):
        set_invoice_status(inv, "aproved")
    assert inv.status is None
    assert "aproved" not in INVOICE_STATUSES


def test_no_module_assigns_invoice_status_directly():
    """Guard: services and API handlers must call set_invoice_status (demo seeding excepted)."""
    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in list((app_dir / "services").glob("*.py")) + list((app_dir / "api").glob("*.py")):
        if path.name == "invoice_status.py":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.match(r"\s*(inv|invoice)\.status\s*=", line):
                offenders.append(f"{path.name}:{n}")
    assert offenders == [], offenders
