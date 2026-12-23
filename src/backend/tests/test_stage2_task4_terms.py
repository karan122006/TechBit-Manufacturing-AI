"""Stage 2 Task 4 tests — payment terms extraction, derivation, and contract_deviation."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.main import app
from app.models.base import Base
from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.services.documents import create_invoice_from_document, save_uploaded_file
from app.services.payment_deadlines import parse_payment_terms_days
from app.services.payment_terms import extract_payment_terms


def test_extract_payment_terms_formats():
    assert extract_payment_terms("Payment Terms: Net 30") == "Net 30"
    assert extract_payment_terms("Terms: 30 days") == "Net 30"
    assert extract_payment_terms("Terms: COD") == "COD"
    assert extract_payment_terms("Payment Terms: Cash on Delivery") == "COD"
    assert extract_payment_terms("Terms: Due on Receipt") == "Due on Receipt"
    assert extract_payment_terms("Notes: none\nNet 45\nThank you") == "Net 45"
    assert extract_payment_terms("No terms present at all") is None


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    client.post("/api/v1/auth/register", json={"email": "admin@t4.com", "full_name": "Admin", "password": "pass1234"})
    tok = client.post("/api/v1/auth/login", json={"email": "admin@t4.com", "password": "pass1234"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/v1/orgs/", json={"slug": f"t4-{uuid4().hex[:8]}", "name": "Terms Mfg"}, headers=headers)
    org_id = UUID(r.json()["id"])

    from app.models.user import User, UserMembership
    db = S()
    u = db.query(User).filter(User.email == "admin@t4.com").first()
    u.role = "admin"
    db.query(UserMembership).filter(UserMembership.user_id == u.id).delete(synchronize_session=False)
    db.add(UserMembership(user_id=u.id, org_id=org_id, role="admin"))
    sup = Supplier(org_id=org_id, display_name="Terms Supplier Sdn Bhd", is_active=True)
    db.add(sup)
    db.flush()
    po_ids = {}
    for label, terms in (("net30", "Net 30"), ("net45", "Net 45"), ("net15", "Net 15")):
        po = PurchaseOrder(org_id=org_id, supplier_id=sup.id, po_number=f"PO-{label.upper()}-1", status="issued", ordered_at=date(2026, 12, 1), payment_terms=terms, currency="MYR", total_amount=Decimal("1000.00"))
        db.add(po)
        db.flush()
        po_ids[label] = po.id
    db.commit()
    sup_id = sup.id
    db.close()

    yield client, S, tmp_path, headers, {"org_id": org_id, "sup_id": sup_id, "po_ids": po_ids}
    app.dependency_overrides.pop(get_db, None)


def _run_pdf(S, tmp_path, org_id, extra_lines, po_no):
    p = tmp_path / f"terms_{uuid4().hex[:8]}.pdf"
    c = canvas.Canvas(str(p))
    all_lines = [
        "Terms Supplier Sdn Bhd", "TAX INVOICE", f"Invoice No: INV-{uuid4().hex[:6]}",
        "Date: 2026-12-01", f"PO No: {po_no}",
        "Widget 10 pieces 100.00 1000.00", "Subtotal: RM 1000.00", "Total: RM 1000.00",
    ] + extra_lines
    y = 790
    for ln in all_lines:
        c.setFont("Helvetica", 10)
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    db = S()
    doc = save_uploaded_file(db, org_id, p.name, "application/pdf", p.read_bytes())
    inv = create_invoice_from_document(db=db, org_id=org_id, document_id=doc.id, use_llm_fallback=False)
    iid = inv.id
    db.close()
    return iid


def _state(S, iid):
    db = S()
    inv = db.query(Invoice).filter(Invoice.id == iid).first()
    st, terms, dd = inv.status, inv.payment_terms, inv.due_date
    exs = [(e.type, e.reason, e.status) for e in db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == iid).all()]
    db.close()
    return st, terms, dd, exs


def test_terms_present_derive_due_date(env):
    _, S, tmp_path, _, ids = env
    iid = _run_pdf(S, tmp_path, ids["org_id"], ["Payment Terms: Net 45"], "PO-NET45-1")
    st, terms, dd, exs = _state(S, iid)
    assert terms == "Net 45", f"payment_terms must be saved, got {terms}"
    assert dd == date(2026, 12, 1) + timedelta(days=45), f"Derived due date wrong: {dd}"
    assert not [e for e in exs if e[0] == "contract_deviation"], f"Unexpected contract_deviation: {exs}"


def test_due_date_present_derive_terms(env):
    _, S, tmp_path, _, ids = env
    iid = _run_pdf(S, tmp_path, ids["org_id"], ["Due Date: 2026-12-16"], "PO-NET15-1")
    st, terms, dd, exs = _state(S, iid)
    assert dd == date(2026, 12, 16)
    assert terms is not None and parse_payment_terms_days(terms) == 15, f"Derived terms wrong: {terms}"
    assert not [e for e in exs if e[0] == "contract_deviation"]


def test_shorter_due_date_than_po_terms_raises_contract_deviation(env):
    client, S, tmp_path, headers, ids = env
    # PO is Net 30, invoice due date is 2026-12-08 (7 days from Dec 1) -> shorter
    iid = _run_pdf(S, tmp_path, ids["org_id"], ["Due Date: 2026-12-08"], "PO-NET30-1")
    st, terms, dd, exs = _state(S, iid)
    cd = [e for e in exs if e[0] == "contract_deviation"]
    assert cd, f"Expected contract_deviation exception, got {exs}"
    assert "Supplier is asking for payment earlier than agreed" in cd[0][1]
    assert st == "exception", f"Invoice with contract_deviation should be in exception status, got {st}"

    # Cannot approve while contract_deviation open
    r = client.post(f"/api/v1/invoices/{iid}/approve", json={}, headers=headers)
    assert r.status_code >= 400


def test_shorter_invoice_terms_even_with_matching_due_date(env):
    _, S, tmp_path, _, ids = env
    # Invoice prints 'Terms: Net 7' (7 days < PO 30) even though due date is +30 days
    iid = _run_pdf(S, tmp_path, ids["org_id"], ["Terms: Net 7", "Due Date: 2026-12-31"], "PO-NET30-1")
    st, terms, dd, exs = _state(S, iid)
    assert terms == "Net 7"
    assert any(e[0] == "contract_deviation" and "earlier than agreed" in e[1] for e in exs), f"Expected contract_deviation from terms: {exs}"


def test_equal_or_longer_terms_no_contract_deviation_and_payment_terms_saved(env):
    _, S, tmp_path, _, ids = env
    iid1 = _run_pdf(S, tmp_path, ids["org_id"], ["Terms: Net 30", "Due Date: 2026-12-31"], "PO-NET30-1")
    st1, terms1, dd1, exs1 = _state(S, iid1)
    assert terms1 == "Net 30" and dd1 == date(2026, 12, 31)
    assert not [e for e in exs1 if e[0] == "contract_deviation"]

    iid2 = _run_pdf(S, tmp_path, ids["org_id"], ["Terms: Net 45", "Due Date: 2027-01-15"], "PO-NET30-1")
    st2, terms2, _, exs2 = _state(S, iid2)
    assert terms2 == "Net 45"
    assert not [e for e in exs2 if e[0] == "contract_deviation"]
