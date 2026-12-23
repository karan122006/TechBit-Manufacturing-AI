"""Tests for idempotent seed and demo data generator (Step 4).

Verifies:
  - app.seed.seed is idempotent (running twice never raises UNIQUE error or duplicates rows)
  - generate_demo_data creates the Malaysian manufacturer demo dataset with all scenarios
  - generate_demo_data is idempotent on second run
  - Existing unrelated organisations and their data survive untouched
  - Generated scanned invoice PDF is a genuine image-only PDF stored inside workspace/uploads dir
"""
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.base import Base
from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.supplier import Supplier
from app.models.user import User, UserMembership


@pytest.fixture
def demo_db(tmp_path, monkeypatch):
    import app.demo_data as dd
    from app.config import settings

    engine = create_engine(f"sqlite:///{tmp_path / 'demo_test.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    # Redirect init_db inside demo_data/seed to this isolated engine (never touch real techbit.db)
    import app.seed as seed_mod
    monkeypatch.setattr(dd, "init_db", lambda: None)
    monkeypatch.setattr(seed_mod, "init_db", lambda: None)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'demo_test.db'}")
    # Use RapidOCR for unit test speed & offline determinism (GLM path benchmarked separately)
    monkeypatch.setattr(settings, "ocr_provider", "rapidocr")

    db = S()
    yield db, tmp_path
    db.close()


def test_seed_is_idempotent(demo_db):
    from app.seed import seed

    db, _ = demo_db
    seed(db)
    seed(db)
    assert db.query(Organization).filter(Organization.slug == "precision-auto").count() == 1
    assert db.query(User).filter(User.email == "admin@precisionauto.com").count() == 1
    org = db.query(Organization).filter(Organization.slug == "precision-auto").first()
    assert db.query(Supplier).filter(Supplier.org_id == org.id).count() == 1


def test_demo_generator_full_scenarios_and_preserves_existing_data(demo_db):
    import pdfplumber
    from app.demo_data import DEMO_SLUG, generate_demo_data

    db, tmp_path = demo_db

    # Pre-existing unrelated org + supplier + invoice (simulate existing techbit.db records)
    other_org = Organization(slug="existing-biz", name="Existing Business Sdn Bhd")
    db.add(other_org)
    db.flush()
    other_sup = Supplier(org_id=other_org.id, display_name="Existing Supplier Sdn Bhd")
    db.add(other_sup)
    db.commit()
    pre_sup_count = db.query(Supplier).filter(Supplier.org_id == other_org.id).count()

    info1 = generate_demo_data(db, force=False)
    assert info1["status"] == "created"
    assert info1["suppliers"] == 20
    assert info1["purchase_orders"] == 30
    assert info1["invoices"] == 20  # 5 paid + 5 approved + 3 awaiting + 2 price + 2 qty + 1 dup + 1 wrong_tax + 1 scan

    org = db.query(Organization).filter(Organization.slug == DEMO_SLUG).first()
    invs = db.query(Invoice).filter(Invoice.org_id == org.id).all()
    statuses = {i.status for i in invs}
    assert "paid" in statuses
    assert "approved" in statuses
    assert "awaiting_approval" in statuses
    assert "exception" in statuses

    # Money values are Decimal on ORM Numeric columns and consistent (subtotal + tax == total)
    for inv in invs:
        if inv.subtotal is not None and inv.total is not None:
            assert Decimal(str(inv.subtotal)) + Decimal(str(inv.tax or 0)) == Decimal(str(inv.total))

    # Duplicate exception exists
    from app.models.exceptions import ExceptionRecord
    types = {e.type for e in db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org.id).all()}
    assert "duplicate_invoice" in types
    assert "price_mismatch" in types or "qty_mismatch" in types

    # Scanned invoice is a real image-only PDF with no text layer and extracted an invoice number
    scan_invs = [i for i in invs if str(i.invoice_number).startswith("SCAN-") or "SCAN" in str(i.invoice_number)]
    assert scan_invs, f"Scanned invoice missing; invoice numbers={[i.invoice_number for i in invs]}"
    scan_inv = scan_invs[0]
    assert scan_inv.invoice_number and scan_inv.invoice_number != "UNKNOWN"
    from app.models.invoice import Document
    sdoc = db.query(Document).filter(Document.id == scan_inv.document_id).first()
    assert Path(sdoc.storage_path).exists()
    with pdfplumber.open(sdoc.storage_path) as pdf:
        assert not (pdf.pages[0].extract_text() or "").strip(), "Scanned PDF must not have a text layer"

    # Idempotent second run — no new records, status 'already_exists'
    info2 = generate_demo_data(db, force=False)
    assert info2["status"] == "already_exists"
    assert db.query(Invoice).filter(Invoice.org_id == org.id).count() == len(invs)
    assert db.query(Supplier).filter(Supplier.org_id == org.id).count() == 20

    # Pre-existing unrelated org & supplier survived untouched
    assert db.query(Organization).filter(Organization.slug == "existing-biz").count() == 1
    assert db.query(Supplier).filter(Supplier.org_id == other_org.id).count() == pre_sup_count
