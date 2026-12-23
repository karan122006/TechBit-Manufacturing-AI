"""Hash-chained audit log model."""
from datetime import datetime
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    BigInteger, DateTime, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AuditLog(Base):
    """Append-only, hash-chained audit trail for all financial changes."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(255), nullable=False)
    before: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    after: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    prev_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class AuditLogCreate:
    """Schema-like helper for creating audit entries."""

    def __init__(
        self,
        org_id: Any,
        actor_type: str,
        action: str,
        entity_type: str,
        entity_id: str,
        actor_id: Optional[str] = None,
        before: Optional[str] = None,
        after: Optional[str] = None,
        reason: Optional[str] = None,
        prev_hash: Optional[str] = None,
        hash_value: Optional[str] = None,
    ):
        self.org_id = org_id
        self.actor_type = actor_type
        self.action = action
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.actor_id = actor_id
        self.before = before
        self.after = after
        self.reason = reason
        self.prev_hash = prev_hash
        self.hash = hash_value
