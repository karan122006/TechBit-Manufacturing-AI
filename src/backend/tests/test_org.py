"""Tests for organization CRUD and multi-tenant isolation (Phase 1)."""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.org import Organization
from app.models.user import User, UserMembership
from app.services.auth import get_password_hash


@pytest.fixture
def db_session():
    """Create an in-memory SQLite database for testing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)
    yield db
    db.close()


def test_create_organization(db_session):
    org = Organization(
        slug="test-org",
        name="Test Manufacturing Sdn Bhd",
        currency="MYR",
        timezone="Asia/Kuala_Lumpur",
        is_active=True,
    )
    db_session.add(org)
    db_session.commit()
    db_session.refresh(org)
    assert org.id is not None
    assert org.slug == "test-org"
    assert org.currency == "MYR"


def test_org_slug_unique(db_session):
    org1 = Organization(slug="unique-org", name="Org One", currency="MYR")
    db_session.add(org1)
    db_session.commit()
    org2 = Organization(slug="unique-org", name="Org Two", currency="MYR")
    db_session.add(org2)
    with pytest.raises(Exception):
        db_session.commit()


def test_multi_tenant_isolation(db_session):
    """Organization A cannot see Organization B's records."""
    org_a = Organization(slug="org-a", name="Org A", currency="MYR")
    org_b = Organization(slug="org-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.commit()

    user_a = User(
        email="user@orga.com",
        full_name="User A",
        hashed_password=get_password_hash("password"),
        role="clerk",
    )
    user_b = User(
        email="user@orgb.com",
        full_name="User B",
        hashed_password=get_password_hash("password"),
        role="clerk",
    )
    db_session.add_all([user_a, user_b])
    db_session.commit()

    mem_a = UserMembership(user_id=user_a.id, org_id=org_a.id, role="clerk")
    mem_b = UserMembership(user_id=user_b.id, org_id=org_b.id, role="clerk")
    db_session.add_all([mem_a, mem_b])
    db_session.commit()

    # Query org A's users only
    org_a_members = (
        db_session.query(UserMembership)
        .filter(UserMembership.org_id == org_a.id)
        .all()
    )
    assert len(org_a_members) == 1
    assert org_a_members[0].user_id == user_a.id

    # Query org B's users only
    org_b_members = (
        db_session.query(UserMembership)
        .filter(UserMembership.org_id == org_b.id)
        .all()
    )
    assert len(org_b_members) == 1
    assert org_b_members[0].user_id == user_b.id


def test_user_cannot_access_other_org(db_session):
    """A user membership in org A does not grant access to org B."""
    org_a = Organization(slug="iso-a", name="Org A", currency="MYR")
    org_b = Organization(slug="iso-b", name="Org B", currency="MYR")
    db_session.add_all([org_a, org_b])
    db_session.commit()

    user = User(
        email="isolated@test.com",
        full_name="Isolated User",
        hashed_password=get_password_hash("password"),
        role="clerk",
    )
    db_session.add(user)
    db_session.commit()

    # User only in org A
    mem = UserMembership(user_id=user.id, org_id=org_a.id, role="clerk")
    db_session.add(mem)
    db_session.commit()

    # Verify user is NOT a member of org B
    cross_mem = (
        db_session.query(UserMembership)
        .filter(
            UserMembership.user_id == user.id,
            UserMembership.org_id == org_b.id,
        )
        .first()
    )
    assert cross_mem is None
