"""Idempotent seed script: creates base demo organization, admin user, and supplier if absent.

Safe to run repeatedly — never duplicates rows and never drops existing data.
"""
from sqlalchemy.orm import Session

from app.database import SessionLocal, init_db
from app.models.org import Organization
from app.models.supplier import Supplier
from app.models.user import User, UserMembership
from app.services.auth import get_password_hash


def seed(db: Session) -> None:
    from app.config import settings

    if settings.is_production:
        raise SystemExit("Refusing to seed demo users (admin123) into a production database.")
    init_db()

    org = db.query(Organization).filter(Organization.slug == "precision-auto").first()
    if not org:
        org = Organization(
            slug="precision-auto",
            name="Precision Auto Components Sdn Bhd",
            currency="MYR",
            timezone="Asia/Kuala_Lumpur",
            is_active=True,
        )
        db.add(org)
        db.flush()

    user = db.query(User).filter(User.email == "admin@precisionauto.com").first()
    if not user:
        user = User(
            email="admin@precisionauto.com",
            full_name="System Administrator",
            hashed_password=get_password_hash("admin123"),
            role="admin",
            is_active=True,
        )
        db.add(user)
        db.flush()

    mem = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == user.id, UserMembership.org_id == org.id)
        .first()
    )
    if not mem:
        db.add(UserMembership(user_id=user.id, org_id=org.id, role="admin"))

    supplier = (
        db.query(Supplier)
        .filter(Supplier.org_id == org.id, Supplier.display_name == "Berjaya Parts Sdn Bhd")
        .first()
    )
    if not supplier:
        db.add(Supplier(
            org_id=org.id,
            display_name="Berjaya Parts Sdn Bhd",
            legal_name="Berjaya Parts Sdn Bhd",
            tax_id="CPT123456789",
            contact_email="accounts@berjayaparts.com",
            bank_last4="1234",
            w9_on_file=True,
            is_active=True,
        ))

    db.commit()
    print(f"Seeded (idempotent): org={org.name} (slug=precision-auto)")
    print("Base login: admin@precisionauto.com / admin123")


if __name__ == "__main__":
    db = SessionLocal()
    try:
        seed(db)
    finally:
        db.close()
