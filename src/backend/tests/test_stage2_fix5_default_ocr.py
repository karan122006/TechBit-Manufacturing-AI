"""Item 5 tests — app default OCR setting must be 'hybrid' (the option benchmarked with 0 false accepts)."""
import io
from pathlib import Path
from uuid import uuid4

from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models.base import Base
from app.models.org import Organization
from app.services.documents import create_invoice_from_document, save_uploaded_file


def test_settings_default_ocr_provider_is_hybrid():
    assert Settings.model_fields["ocr_provider"].default == "hybrid"
    s = Settings(_env_file=None)
    assert s.ocr_provider == "hybrid"


def test_create_invoice_from_document_defaults_to_hybrid_ocr_option(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    S = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = S()
    org = Organization(slug=f"ocr5-{uuid4().hex[:6]}", name="OCR Default Org")
    db.add(org)
    db.commit()

    import tempfile
    from pathlib import Path as P
    with tempfile.TemporaryDirectory() as td:
        p = P(td) / "inv.pdf"
        c = canvas.Canvas(str(p))
        for y, ln in [(790, "Sinar Elektronik Sdn Bhd"), (760, "Invoice No: INV-OCR-1"), (740, "Date: 2026-12-01"),
                      (700, "Bolt 10 pieces 10.00 100.00"), (670, "Subtotal: RM 100.00"), (650, "Total: RM 100.00")]:
            c.drawString(40, y, ln)
        c.save()
        doc = save_uploaded_file(db, org.id, "inv.pdf", "application/pdf", p.read_bytes())

        import app.services.invoice_pipeline as ip
        orig_run = ip.run_invoice_extraction
        captured = {}

        def spy_run(*args, **kwargs):
            captured["ocr_option"] = kwargs.get("ocr_option")
            return orig_run(*args, **kwargs)

        monkeypatch.setattr(ip, "run_invoice_extraction", spy_run)
        create_invoice_from_document(db=db, org_id=org.id, document_id=doc.id, ocr_provider=None, use_llm_fallback=False)
        assert captured.get("ocr_option") == "hybrid", f"Default OCR option passed to pipeline was {captured.get('ocr_option')}, expected 'hybrid'"
    db.close()
