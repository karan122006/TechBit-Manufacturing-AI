"""Stage 3 capture-everything models: generic extracted entities and org-defined custom fields."""
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import Boolean, ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ExtractedEntity(Base):
    """Generic captured field/entity/table cell found on a document alongside core fields."""

    __tablename__ = "extracted_entities"
    __table_args__ = (
        Index("ix_extracted_entities_invoice_type", "invoice_id", "type"),
        Index("ix_extracted_entities_org_type", "org_id", "type"),
    )

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    invoice_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=True, index=True
    )
    document_id: Mapped[Optional[Any]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)

    label: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    entity_type: Mapped[str] = mapped_column("type", String(80), nullable=False)
    page: Mapped[int] = mapped_column(nullable=False, default=1)
    bbox: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Numeric(6, 4), nullable=False, default=0.99)
    source_engine: Mapped[str] = mapped_column(String(120), nullable=False, default="unknown")


class CustomFieldDefinition(Base):
    """Org-defined custom extraction field — admin adds name, multilingual synonyms and type (no code change)."""

    __tablename__ = "custom_field_definitions"
    __table_args__ = (
        UniqueConstraint("org_id", "name", name="uq_custom_field_org_name"),
    )

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    synonyms: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    field_type: Mapped[str] = mapped_column(String(40), nullable=False, default="text")
    regex_pattern: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[Any]] = mapped_column(UUID(as_uuid=True), nullable=True)
