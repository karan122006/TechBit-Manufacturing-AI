"""Matching result models."""
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    DateTime, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class MatchResult(Base):
    """Deterministic match result for an invoice."""

    __tablename__ = "match_results"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    invoice_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True, unique=True
    )
    verdict: Mapped[str] = mapped_column(
        String(50), nullable=False
    )
    tolerance_pct: Mapped[float] = mapped_column(Numeric(6, 5), nullable=False)
    tolerance_abs: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    expected_total: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    total_delta: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    amount_at_risk: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    lines_verified: Mapped[int] = mapped_column(default=0, nullable=False)
    lines_total: Mapped[int] = mapped_column(default=0, nullable=False)
    computed_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)


class MatchLineResult(Base):
    """Per-line match verdict with hold amount."""

    __tablename__ = "match_line_results"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    match_result_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    invoice_line_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    po_line_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    grn_qty: Mapped[Optional[float]] = mapped_column(Numeric(12, 3), nullable=True)
    accepted_qty: Mapped[Optional[float]] = mapped_column(Numeric(12, 3), nullable=True)
    expected_unit_price: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 4), nullable=True
    )
    expected_source: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    expected_amount: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    delta_amount: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    delta_pct: Mapped[Optional[float]] = mapped_column(Numeric(8, 5), nullable=True)
    allowed_amount: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    verdict: Mapped[str] = mapped_column(String(50), nullable=False)
    hold_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
