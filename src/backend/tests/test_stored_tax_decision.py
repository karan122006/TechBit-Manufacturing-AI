"""R6: saved invoices get one tax decision, and a field correction re-runs the gate with it."""
import ast
import pathlib
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.invoice import Invoice, InvoiceField, InvoiceLine
from app.models.org import Organization
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.models.user import User
from app.services.documents import correct_invoice_field
from app.services.invoice_assessment import assess_stored_invoice, is_malaysian_stored

SERVICES = pathlib.Path(__file__).resolve().parents[1] / "app" / "services"


def test_regime_of_saved_invoice():
    assert is_malaysian_stored(SimpleNamespace(currency="MYR", tax_country=None))
    assert is_malaysian_stored(SimpleNamespace(currency=None, tax_country="MY"))
    assert not is_malaysian_stored(SimpleNamespace(currency="EUR", tax_country="DE"))
    assert not is_malaysian_stored(SimpleNamespace(currency="MYR", tax_country="SG"))


def test_wrong_malaysian_sst_is_flagged():
    inv = SimpleNamespace(currency="MYR", tax_country="MY", subtotal=Decimal("1000.00"), tax=Decimal("50.00"),
                          total=Decimal("1050.00"), freight=Decimal("0"), tax_rate=Decimal("0.10"), invoice_date=None)
    line = SimpleNamespace(line_no=1, description="Bolts", qty=Decimal("100"), uom="pcs",
                           unit_price=Decimal("10"), amount=Decimal("1000.00"))
    v = assess_stored_invoice(inv, [line])
    assert v["engine"] == "MY"
    assert v["tax_issues"] and v["reason"].startswith("Incorrect tax")


def test_only_invoice_assessment_chooses_the_tax_engine():
    """Guard: services may not call the two tax validators directly (they ask invoice_assessment)."""
    allowed = {"invoice_assessment.py", "tax_validation.py", "tax_engine.py"}
    offenders = []
    for path in SERVICES.glob("*.py"):
        if path.name in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in ("validate_invoice_tax_and_math", "validate_invoice_global"):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def test_correct_multi_rate_invoice_leaves_review_after_confirmation(db):
    """A German invoice with 19% and 7% lines used to stay in extraction_review after every
    correction, because the gate re-run applied the single-rate rule without the tax decision."""
    org = Organization(slug=f"r6-{uuid4().hex[:6]}", name="R6 GmbH")
    db.add(org); db.flush()
    user = User(email=f"r6-{uuid4().hex[:6]}@x.test", full_name="Clerk", hashed_password="x")
    db.add(user); db.flush()
    sup = Supplier(org_id=org.id, display_name="Müller Technik GmbH", is_active=True)
    db.add(sup); db.flush()
    po = PurchaseOrder(org_id=org.id, supplier_id=sup.id, po_number="PO-DE-1", status="issued",
                       ordered_at=date(2026, 12, 1), payment_terms="Net 30", currency="EUR",
                       total_amount=Decimal("2011.00"))
    db.add(po); db.flush()
    inv = Invoice(document_id=uuid4(), org_id=org.id, supplier_id=sup.id, po_id=po.id,
                  invoice_number="RE-2026-77", invoice_number_norm="RE202677", invoice_date=date(2026, 12, 20),
                  currency="EUR", tax_country="DE", subtotal=Decimal("1700.00"), tax=Decimal("311.00"),
                  total=Decimal("2011.00"), status="extraction_review")
    db.add(inv); db.flush()
    db.add_all([
        InvoiceLine(invoice_id=inv.id, line_no=1, description="Spindle (19%)", qty=Decimal("2"),
                    uom="pcs", unit_price=Decimal("800"), amount=Decimal("1600.00")),
        InvoiceLine(invoice_id=inv.id, line_no=2, description="Manual (7%)", qty=Decimal("2"),
                    uom="pcs", unit_price=Decimal("50"), amount=Decimal("100.00")),
    ])
    values = {"invoice_number": "RE-2026-77", "invoice_date": "2026-12-20", "supplier_name": "Müller Technik GmbH",
              "subtotal": "1700.00", "tax": "311.00", "total": "2011.00", "po_number": "PO-DE-1"}
    for name, val in values.items():
        db.add(InvoiceField(invoice_id=inv.id, field=name, value=val, confidence=Decimal("0.99"), version=1,
                            source="ocr_rapidocr",
                            validation_status="pending_review" if name == "total" else "validated"))
    db.commit()

    correct_invoice_field(db, inv.id, "total", "2011.00", user.id)
    db.refresh(inv)
    assert inv.status != "extraction_review", inv.status
