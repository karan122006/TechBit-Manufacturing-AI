"""Payment tracking and policy models."""
from datetime import date
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    Date, DateTime, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PaymentRecord(Base):
    """Payment tracking (no actual bank execution in MVP)."""

    __tablename__ = "payment_records"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    invoice_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="MYR", nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(50), default="scheduled", nullable=False
    )
    method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_by: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class TolerancePolicy(Base):
    """Configurable matching tolerances per organization."""

    __tablename__ = "tolerance_policies"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    pct: Mapped[float] = mapped_column(Numeric(6, 5), default=0.02, nullable=False)
    abs_amount: Mapped[float] = mapped_column(
        Numeric(12, 2), default=25.00, nullable=False
    )


class UOMConversion(Base):
    """Configurable unit of measure conversion factors."""

    __tablename__ = "uom_conversions"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    from_uom: Mapped[str] = mapped_column(String(50), nullable=False)
    to_uom: Mapped[str] = mapped_column(String(50), nullable=False)
    conversion_factor: Mapped[float] = mapped_column(
        Numeric(12, 6), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
