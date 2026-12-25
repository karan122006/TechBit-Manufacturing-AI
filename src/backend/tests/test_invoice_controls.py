"""A1: one catalogue of control checks; the four check paths write exceptions only through it."""
import ast
import pathlib
from decimal import Decimal
from types import SimpleNamespace

from app.services import invoice_controls as ctl

SERVICES = pathlib.Path(__file__).resolve().parents[1] / "app" / "services"


def test_paths_write_exceptions_only_through_invoice_controls():
    """Guard: upload, process/approve, re-check and field correction may not call upsert_open_exception."""
    offenders = []
    for name in ("documents.py", "recheck_controls.py"):
        tree = ast.parse((SERVICES / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (getattr(node.func, "id", None) or getattr(node.func, "attr", None)) == "upsert_open_exception":
                offenders.append(f"{name}:{node.lineno}")
    assert not offenders, offenders


def test_findings_have_one_wording():
    assert ctl.missing_po_finding()["reason"] == "Invoice has no linked purchase order (PO number missing or not found)"
    assert "PO-77" in ctl.missing_po_finding("PO-77")["reason"]
    assert ctl.duplicate_finding({"hard_block": False}) is None
    d = ctl.duplicate_finding({"hard_block": True, "best_match_number": "INV-1"})
    assert d["type"] == "duplicate_invoice" and "INV-1" in d["reason"]
    assert ctl.extraction_finding([], []) is None
    assert "pending_review: total" in ctl.extraction_finding([], ["total"])["reason"]


def test_tax_finding_follows_the_engine():
    assert ctl.tax_finding({"tax_issues": []}) is None
    my = ctl.tax_finding({"engine": "MY", "tax_issues": [{"detail": "SST 5% != 10%"}], "reason": ""})
    assert my["reason"] == "Incorrect tax: SST 5% != 10%" and "SST" in my["recommended_resolution"]
    de = ctl.tax_finding({"engine": "global", "country": "DE", "tax_issues": [{"detail": "x"}], "reason": "Incorrect tax (DE / EUR): x"})
    assert de["recommended_resolution"].startswith("Verify DE") and de["assigned_role"] == "manager"


def test_po_supplier_finding_uses_supplier_identity_rule():
    po = SimpleNamespace(supplier_id=1, po_number="PO-9", payment_terms="Net 30")
    assert ctl.po_supplier_finding(po, 1, "A", "A") is None
    f = ctl.po_supplier_finding(po, 2, "B Sdn Bhd", "A Sdn Bhd")
    assert f["type"] == "supplier_mismatch" and "A Sdn Bhd" in f["reason"]
    assert ctl.contract_finding("Net 30", None, None, None) is None
