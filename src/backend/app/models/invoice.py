"""Document and invoice models."""
from datetime import date, datetime
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Document(Base):
    """Uploaded source document (PDF, image, etc.)."""

    __tablename__ = "documents"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(50), default="upload", nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mime: Mapped[str] = mapped_column(String(100), nullable=False)
    page_count: Mapped[Optional[int]] = mapped_column(nullable=True)
    phash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    original_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ocr_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    received_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)


class Invoice(Base):
    """Supplier invoice header with status lifecycle."""

    __tablename__ = "invoices"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    document_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    supplier_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    po_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    invoice_number: Mapped[str] = mapped_column(String(100), nullable=False)
    invoice_number_norm: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    invoice_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    payment_terms: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    myinvois_uid: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # What MyInvois says about that e-invoice (filled by an e-invoice check)
    myinvois_validated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    myinvois_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    myinvois_rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    myinvois_reject_reason: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    myinvois_status: Mapped[Optional[str]] = mapped_column(String(30), default="not_submitted", nullable=True)
    tax_rate: Mapped[Optional[float]] = mapped_column(Numeric(6, 5), nullable=True)
    tax_country: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    tax_currency: Mapped[Optional[str]] = mapped_column(String(3), nullable=True)
    jurisdiction_confidence: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    jurisdiction_evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="MYR", nullable=False)
    subtotal: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    tax: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    freight: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    total: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(
        String(50), default="received", nullable=False, index=True
    )
    doc_confidence: Mapped[Optional[float]] = mapped_column(
        Numeric(4, 3), nullable=True
    )
    gate_passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duplicate_of: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    touchless: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    human_touches: Mapped[int] = mapped_column(default=0, nullable=False)


class InvoiceLine(Base):
    """Line item on an invoice."""

    __tablename__ = "invoice_lines"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    invoice_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    line_no: Mapped[int] = mapped_column(nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    sku: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    item_id: Mapped[Optional[Any]] = mapped_column(UUID(as_uuid=True), nullable=True)
    qty: Mapped[Optional[float]] = mapped_column(Numeric(12, 3), nullable=True)
    uom: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    unit_price: Mapped[Optional[float]] = mapped_column(Numeric(12, 4), nullable=True)
    amount: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    po_line_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    hs_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    discount_pct: Mapped[Optional[float]] = mapped_column(Numeric(8, 3), nullable=True)
    tax_rate: Mapped[Optional[float]] = mapped_column(Numeric(8, 5), nullable=True)
    batch: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)


class InvoiceField(Base):
    """Per-field extraction metadata with confidence, bbox, and validation status."""

    __tablename__ = "invoice_fields"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    invoice_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False)
    raw_confidence: Mapped[Optional[float]] = mapped_column(
        Numeric(4, 3), nullable=True
    )
    bbox: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(
        String(50), nullable=False
    )
    version: Mapped[int] = mapped_column(default=1, nullable=False)
    set_by: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    validation_status: Mapped[str] = mapped_column(
        String(50), default="pending", nullable=False
    )
