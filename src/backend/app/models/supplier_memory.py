"""Supplier layout memory — learns label patterns from user field corrections."""
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SupplierLayoutMemory(Base):
    """Learned field-label patterns per supplier (and org-scoped).

    When a user corrects a field, we extract the label prefix on the matched line
    (e.g., 'Bill Ref' from 'Bill Ref: INV-99') and apply it to future invoices
    from the same supplier before generic parsing or LLM fallback.
    """

    __tablename__ = "supplier_layout_memory"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    supplier_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    field_name: Mapped[str] = mapped_column(String(60), nullable=False)
    label_pattern: Mapped[str] = mapped_column(String(120), nullable=False)
    example_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
