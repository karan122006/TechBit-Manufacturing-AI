"""Goods receipt and quality inspection models."""
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class GoodsReceipt(Base):
    """Goods receipt note (GRN) header linked to a PO."""

    __tablename__ = "goods_receipts"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    po_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    grn_number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    received_by: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    delivery_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    warehouse_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(50), default="manual", nullable=False)
    attachment_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Relationships
    lines: Mapped[list["GoodsReceiptLine"]] = relationship(
        "GoodsReceiptLine", back_populates="grn", cascade="all, delete-orphan"
    )

    @property
    def total_qty_received(self) -> Decimal:
        """Sum of all quantities received across GRN lines."""
        return sum(
            (Decimal(str(ln.qty_received)) for ln in self.lines or []),
            Decimal("0"),
        )


class GoodsReceiptLine(Base):
    """Line item on a GRN linked to a PO line."""

    __tablename__ = "grn_lines"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    grn_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("goods_receipts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    po_line_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("po_lines.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    qty_received: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    uom: Mapped[str] = mapped_column(String(50), nullable=False)

    grn: Mapped["GoodsReceipt"] = relationship(
        "GoodsReceipt", back_populates="lines"
    )
    po_line: Mapped["PurchaseOrderLine"] = relationship(
        "PurchaseOrderLine", back_populates="grn_lines"
    )


class QualityInspection(Base):
    """Quality inspection result: accepted / rejected / pending quantities."""

    __tablename__ = "quality_inspections"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    grn_line_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    qty_inspected: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    qty_accepted: Mapped[float] = mapped_column(Numeric(12, 3), default=0, nullable=False)
    qty_rejected: Mapped[float] = mapped_column(Numeric(12, 3), default=0, nullable=False)
    qty_pending: Mapped[float] = mapped_column(Numeric(12, 3), default=0, nullable=False)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    inspection_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    inspected_by: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attachment_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    @property
    def quantity_balance_valid(self) -> bool:
        """Enforce: qty_inspected = qty_accepted + qty_rejected + qty_pending."""
        inspected = Decimal(str(self.qty_inspected))
        accepted = Decimal(str(self.qty_accepted))
        rejected = Decimal(str(self.qty_rejected))
        pending = Decimal(str(self.qty_pending))
        return inspected == (accepted + rejected + pending)
