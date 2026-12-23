"""Purchase order models."""
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import (
    Boolean, Date, ForeignKey, Numeric, String, Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

# PO status lifecycle
PO_STATUS_DRAFT = "draft"
PO_STATUS_ISSUED = "issued"
PO_STATUS_PARTIAL = "partially_fulfilled"
PO_STATUS_FULFILLED = "fulfilled"
PO_STATUS_CANCELLED = "cancelled"
PO_STATUS_CLOSED = "closed"

VALID_PO_STATUSES = {
    PO_STATUS_DRAFT, PO_STATUS_ISSUED, PO_STATUS_PARTIAL,
    PO_STATUS_FULFILLED, PO_STATUS_CANCELLED, PO_STATUS_CLOSED,
}


class PurchaseOrder(Base):
    """Purchase order header."""

    __tablename__ = "purchase_orders"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    supplier_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    po_number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(50), default=PO_STATUS_DRAFT, nullable=False
    )
    ordered_at: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    payment_terms: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="MYR", nullable=False)
    total_amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    is_blanket: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        "PurchaseOrderLine", back_populates="po", cascade="all, delete-orphan"
    )

    @property
    def outstanding_amount(self) -> Decimal:
        """Total amount minus invoiced amount (from cumulative line tracking)."""
        invoiced = sum(
            (Decimal(str(ln.qty_invoiced_cumulative)) * Decimal(str(ln.unit_price)))
            for ln in self.lines or []
        )
        return Decimal(str(self.total_amount)) - invoiced

    @property
    def is_fully_received(self) -> bool:
        """All lines received cumulatively equal to or greater than ordered."""
        return all(
            Decimal(str(ln.qty_received_cumulative)) >= Decimal(str(ln.qty_ordered))
            for ln in self.lines or []
        )

    @property
    def is_fully_invoiced(self) -> bool:
        """All lines invoiced cumulatively equal to or greater than ordered."""
        return all(
            Decimal(str(ln.qty_invoiced_cumulative)) >= Decimal(str(ln.qty_ordered))
            for ln in self.lines or []
        )


class PurchaseOrderLine(Base):
    """Line item on a purchase order with cumulative tracking."""

    __tablename__ = "po_lines"

    id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    po_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(nullable=False)
    item_id: Mapped[Optional[Any]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    sku: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    supplier_item_code: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )
    qty_ordered: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    uom: Mapped[str] = mapped_column(String(50), nullable=False)
    unit_price: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    qty_received_cumulative: Mapped[float] = mapped_column(
        Numeric(12, 3), default=0, nullable=False
    )
    qty_invoiced_cumulative: Mapped[float] = mapped_column(
        Numeric(12, 3), default=0, nullable=False
    )
    qty_accepted_cumulative: Mapped[float] = mapped_column(
        Numeric(12, 3), default=0, nullable=False
    )
    qty_rejected_cumulative: Mapped[float] = mapped_column(
        Numeric(12, 3), default=0, nullable=False
    )

    # Relationships
    po: Mapped["PurchaseOrder"] = relationship(
        "PurchaseOrder", back_populates="lines"
    )
    grn_lines: Mapped[list["GoodsReceiptLine"]] = relationship(
        "GoodsReceiptLine", back_populates="po_line"
    )

    @property
    def outstanding_qty(self) -> Decimal:
        """Quantity still to be received."""
        return Decimal(str(self.qty_ordered)) - Decimal(str(self.qty_received_cumulative))

    @property
    def invoiced_outstanding_qty(self) -> Decimal:
        """Quantity invoiced but not yet received."""
        received = Decimal(str(self.qty_received_cumulative))
        invoiced = Decimal(str(self.qty_invoiced_cumulative))
        return max(invoiced - received, Decimal("0"))

    @property
    def accepted_outstanding_qty(self) -> Decimal:
        """Quantity received but not yet accepted by quality."""
        received = Decimal(str(self.qty_received_cumulative))
        accepted = Decimal(str(self.qty_accepted_cumulative))
        return max(received - accepted, Decimal("0"))
