"""Exception management models."""
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    DateTime, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ExceptionRecord(Base):
    """Exception register entry."""

    __tablename__ = "exceptions"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    invoice_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    type: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(50), default="open", nullable=False, index=True
    )
    amount_at_risk: Mapped[float] = mapped_column(
        Numeric(12, 2), default=0, nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_resolution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    assigned_to: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    assigned_role: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    # Who the problem was last escalated to. Kept apart from assigned_to, which blocks approval by that person.
    escalated_to_id: Mapped[Optional[Any]] = mapped_column(UUID(as_uuid=True), nullable=True)  # team member only
    escalated_to_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    escalated_to_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    priority: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # high | medium | low
    sla_due_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
    resolved_at: Mapped[Optional[DateTime]] = mapped_column(
        DateTime, nullable=True
    )


class ExceptionAction(Base):
    """One-click action taken on an exception."""

    __tablename__ = "exception_actions"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    exception_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    actor_role: Mapped[str] = mapped_column(String(50), nullable=False)
    decided_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    pay_amount: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    hold_amount: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 2), nullable=True
    )


class Approval(Base):
    """Approval record with segregation of duties enforcement."""

    __tablename__ = "approvals"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    exception_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    actor_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    pay_amount: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    hold_amount: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
