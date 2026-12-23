"""Revoked JWT token IDs (jti) persisted in SQLite on logout."""
from datetime import datetime
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RevokedToken(Base):
    """Stores revoked JWT jti identifiers so logged-out tokens are rejected server-side."""

    __tablename__ = "revoked_tokens"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[Optional[Any]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
