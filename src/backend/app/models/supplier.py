"""Supplier master data model."""
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import Boolean, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Supplier(Base):
    """Supplier master record with contact, tax, and bank details."""

    __tablename__ = "suppliers"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # The supplier's code in the customer's accounting software (AutoCount creditor code, SQL Account code)
    accounting_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    legal_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    tax_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sst_number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    gstin_number: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    msme_status: Mapped[Optional[str]] = mapped_column(String(30), default="standard", nullable=True)
    tax_id_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    bank_fingerprint: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    bank_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)
    w9_on_file: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
