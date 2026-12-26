"""Organization (tenant) model."""
from datetime import date
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import JSON, Boolean, Date, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Organization(Base):
    """Multi-tenant organization / company."""

    __tablename__ = "orgs"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="MYR", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kuala_Lumpur", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # The company's tax identification number (TIN), as registered with LHDN; needed for MyInvois.
    tax_id: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    # Job titles the admin offers when adding people; None = the suggested list
    positions: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # The company's own email account for outgoing messages; the password is encrypted (services/mailer.py)
    smtp_host: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    smtp_port: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    smtp_user: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    smtp_password_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    smtp_from: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Subscription (billed by Eunomic; recorded by Eunomic staff while billing is manual)
    plan: Mapped[str] = mapped_column(String(30), default="standard", nullable=False)
    subscription_status: Mapped[str] = mapped_column(String(20), default="trial", nullable=False)
    paid_until: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
