"""Tests for supplier CRUD (Phase 1)."""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.org import Organization
from app.models.supplier import Supplier


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


def test_create_supplier(db_session):
    org = Organization(slug="sup-test", name="Supplier Test Co", currency="MYR")
    db_session.add(org)
    db_session.commit()

    supplier = Supplier(
        org_id=org.id,
        display_name="Test Supplier Sdn Bhd",
        legal_name="Test Supplier Sdn Bhd",
        tax_id="CPT999888777",
        contact_email="test@supplier.com",
        bank_last4="5678",
        w9_on_file=True,
        is_active=True,
    )
    db_session.add(supplier)
    db_session.commit()
    db_session.refresh(supplier)

    assert supplier.id is not None
    assert supplier.org_id == org.id
    assert supplier.display_name == "Test Supplier Sdn Bhd"
    assert supplier.w9_on_file is True


def test_supplier_org_isolation(db_session):
    org_a = Organization(slug="sup-a", name="Org A", currency="MYR")
    org_b = Organization(slug="sup-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.commit()

    sup_a = Supplier(org_id=org_a.id, display_name="Supplier A")
    sup_b = Supplier(org_id=org_b.id, display_name="Supplier B")
    db_session.add_all([sup_a, sup_b])
    db_session.commit()

    org_a_suppliers = (
        db_session.query(Supplier).filter(Supplier.org_id == org_a.id).all()
    )
    assert len(org_a_suppliers) == 1
    assert org_a_suppliers[0].display_name == "Supplier A"

    org_b_suppliers = (
        db_session.query(Supplier).filter(Supplier.org_id == org_b.id).all()
    )
    assert len(org_b_suppliers) == 1
    assert org_b_suppliers[0].display_name == "Supplier B"
