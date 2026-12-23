"""Tests for Unit of Measure conversions (Phase 2)."""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.org import Organization
from app.models.payment import UOMConversion
from app.services.uom import (
    SUPPORTED_UOMS, convert_quantity, create_uom_conversion, list_uom_conversions,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


@pytest.fixture
def sample_org(db_session):
    org = Organization(slug="uom-test-org", name="UOM Test Org", currency="MYR")
    db_session.add(org)
    db_session.commit()
    db_session.refresh(org)
    return org


def test_supported_uoms(db_session):
    """Supported UOMs include pieces, kg, tonnes, metres, litres, boxes."""
    expected = {"pieces", "kg", "tonnes", "metres", "litres", "boxes"}
    assert SUPPORTED_UOMS == expected


def test_create_uom_conversion(db_session, sample_org):
    """Create a UOM conversion rule: 1 box = 10 pieces."""
    conversion = create_uom_conversion(
        db=db_session,
        org_id=sample_org.id,
        from_uom="boxes",
        to_uom="pieces",
        conversion_factor=10.0,
        effective_from=date.today(),
        actor_id=uuid4(),
    )

    assert conversion.id is not None
    assert conversion.from_uom == "boxes"
    assert conversion.to_uom == "pieces"
    assert Decimal(str(conversion.conversion_factor)) == Decimal("10.0")


def test_convert_quantity(db_session, sample_org):
    """Convert 5 boxes to pieces using factor 10."""
    create_uom_conversion(
        db=db_session,
        org_id=sample_org.id,
        from_uom="boxes",
        to_uom="pieces",
        conversion_factor=10.0,
        effective_from=date.today(),
        actor_id=uuid4(),
    )

    result = convert_quantity(
        db=db_session,
        org_id=sample_org.id,
        from_uom="boxes",
        to_uom="pieces",
        quantity=5,
    )

    assert result == Decimal("50")


def test_convert_same_uom_returns_original(db_session, sample_org):
    """Converting pieces to pieces returns the original quantity."""
    result = convert_quantity(
        db=db_session,
        org_id=sample_org.id,
        from_uom="pieces",
        to_uom="pieces",
        quantity=100,
    )
    assert result == Decimal("100")


def test_no_conversion_rule_raises_error(db_session, sample_org):
    """No conversion rule configured should raise ValueError."""
    with pytest.raises(ValueError, match="No conversion rule configured"):
        convert_quantity(
            db=db_session,
            org_id=sample_org.id,
            from_uom="kg",
            to_uom="pieces",
            quantity=10,
        )


def test_unsupported_uom_raises_error(db_session, sample_org):
    """Using unsupported UOM should raise ValueError."""
    with pytest.raises(ValueError, match="Unsupported"):
        create_uom_conversion(
            db=db_session,
            org_id=sample_org.id,
            from_uom="gallons",
            to_uom="litres",
            conversion_factor=3.785,
            effective_from=date.today(),
            actor_id=uuid4(),
        )


def test_uom_org_isolation(db_session):
    """Org B cannot see Org A's UOM conversions."""
    org_a = Organization(slug="uom-a", name="Org A", currency="MYR")
    org_b = Organization(slug="uom-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.commit()

    create_uom_conversion(
        db=db_session,
        org_id=org_a.id,
        from_uom="boxes",
        to_uom="pieces",
        conversion_factor=10.0,
        effective_from=date.today(),
        actor_id=uuid4(),
    )

    conversions_a = list_uom_conversions(db=db_session, org_id=org_a.id)
    assert len(conversions_a) == 1

    conversions_b = list_uom_conversions(db=db_session, org_id=org_b.id)
    assert len(conversions_b) == 0
