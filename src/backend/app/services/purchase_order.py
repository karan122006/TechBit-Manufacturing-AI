"""Purchase order service with audit logging and cumulative quantity tracking."""
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.audit import AuditLogCreate
from app.models.exceptions import Approval, ExceptionAction, ExceptionRecord
from app.models.invoice import Invoice, InvoiceLine
from app.models.purchase_order import (
    PO_STATUS_CLOSED, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_FULFILLED, PO_STATUS_ISSUED, PO_STATUS_PARTIAL,
    PurchaseOrder, PurchaseOrderLine,
)
from app.models.supplier import Supplier
from app.services.audit import create_audit_entry, get_last_audit_hash


def create_purchase_order(
    db: Session,
    org_id: UUID,
    supplier_id: UUID,
    po_number: str,
    ordered_at: date,
    currency: str = "MYR",
    total_amount: float = 0.0,
    delivery_date: Optional[date] = None,
    payment_terms: Optional[str] = None,
    is_blanket: bool = False,
    actor_id: Optional[UUID] = None,
    lines: Optional[list[dict]] = None,
) -> PurchaseOrder:
    """Create a new purchase order in draft status with audit trail."""
    po = PurchaseOrder(
        org_id=org_id,
        supplier_id=supplier_id,
        po_number=po_number,
        status=PO_STATUS_DRAFT,
        ordered_at=ordered_at,
        delivery_date=delivery_date,
        payment_terms=payment_terms,
        currency=currency,
        total_amount=total_amount,
        is_blanket=is_blanket,
    )
    db.add(po)
    db.flush()

    # Add lines if provided
    if lines:
        for line_no, line_data in enumerate(lines, start=1):
            line = PurchaseOrderLine(
                po_id=po.id,
                line_no=line_no,
                item_id=line_data.get("item_id"),
                description=line_data["description"],
                sku=line_data.get("sku"),
                supplier_item_code=line_data.get("supplier_item_code"),
                qty_ordered=line_data["qty_ordered"],
                uom=line_data["uom"],
                unit_price=line_data["unit_price"],
                amount=line_data["amount"],
            )
            db.add(line)

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="po.created",
        entity_type="purchase_order",
        entity_id=str(po.id),
        before=None,
        after={
            "po_number": po_number,
            "supplier_id": str(supplier_id),
            "status": po.status,
            "total_amount": total_amount,
            "currency": currency,
        },
        reason="Purchase order created in draft status",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(po)
    return po


def issue_purchase_order(
    db: Session,
    po: PurchaseOrder,
    actor_id: Optional[UUID] = None,
) -> PurchaseOrder:
    """Transition PO from draft to issued."""
    if po.status != PO_STATUS_DRAFT:
        raise ValueError(f"Cannot issue PO in status '{po.status}'. Must be 'draft'.")
    prev_status = po.status
    po.status = PO_STATUS_ISSUED
    _audit_po_status_change(db, po, prev_status, PO_STATUS_ISSUED, actor_id, "PO issued to supplier")
    db.commit()
    db.refresh(po)
    return po


def cancel_purchase_order(
    db: Session,
    po: PurchaseOrder,
    actor_id: Optional[UUID] = None,
    reason: Optional[str] = None,
) -> PurchaseOrder:
    """Cancel a PO. Cannot cancel if already fulfilled or closed."""
    if po.status in (PO_STATUS_FULFILLED, PO_STATUS_CLOSED, PO_STATUS_CANCELLED):
        raise ValueError(f"Cannot cancel PO in status '{po.status}'.")
    prev_status = po.status
    po.status = PO_STATUS_CANCELLED
    _audit_po_status_change(
        db, po, prev_status, PO_STATUS_CANCELLED, actor_id,
        reason or "Purchase order cancelled"
    )
    db.commit()
    db.refresh(po)
    return po


def close_purchase_order(
    db: Session,
    po: PurchaseOrder,
    actor_id: Optional[UUID] = None,
) -> PurchaseOrder:
    """Close a PO (mark as complete, no more activity expected)."""
    if po.status == PO_STATUS_CLOSED:
        raise ValueError("PO is already closed.")
    prev_status = po.status
    po.status = PO_STATUS_CLOSED
    _audit_po_status_change(db, po, prev_status, PO_STATUS_CLOSED, actor_id, "Purchase order closed")
    db.commit()
    db.refresh(po)
    return po


def update_purchase_order(
    db: Session,
    po: PurchaseOrder,
    updates: dict[str, Any],
    actor_id: Optional[UUID] = None,
) -> PurchaseOrder:
    """Update PO fields with audit trail."""
    if po.status in (PO_STATUS_FULFILLED, PO_STATUS_CLOSED):
        raise ValueError(f"Cannot update PO in status '{po.status}'.")
    before = {k: getattr(po, k) for k in updates if hasattr(po, k)}
    for field, value in updates.items():
        if hasattr(po, field):
            setattr(po, field, value)
    after = {k: getattr(po, k) for k in updates if hasattr(po, k)}
    prev_hash = get_last_audit_hash(db, po.org_id)
    create_audit_entry(
        db=db,
        org_id=po.org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="po.updated",
        entity_type="purchase_order",
        entity_id=str(po.id),
        before=str(before),
        after=str(after),
        reason="Purchase order fields updated",
        prev_hash=prev_hash,
        hash_value="",
    )
    db.commit()
    db.refresh(po)
    return po


def get_purchase_order(db: Session, po_id: UUID, org_id: UUID) -> Optional[PurchaseOrder]:
    """Get a PO by ID within an organization (tenant isolation)."""
    return (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.id == po_id, PurchaseOrder.org_id == org_id)
        .first()
    )


def list_purchase_orders(
    db: Session,
    org_id: UUID,
    status: Optional[str] = None,
    supplier_id: Optional[UUID] = None,
) -> list[PurchaseOrder]:
    """List POs for an organization with optional filters."""
    query = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id)
    if status:
        query = query.filter(PurchaseOrder.status == status)
    if supplier_id:
        query = query.filter(PurchaseOrder.supplier_id == supplier_id)
    return query.all()


def update_po_cumulative_quantities(
    db: Session,
    po: PurchaseOrder,
    actor_id: Optional[UUID] = None,
) -> PurchaseOrder:
    """Recalculate cumulative quantities on PO lines from GRNs and inspections."""
    from app.models.goods_receipt import GoodsReceiptLine
    from app.models.quality_inspections import QualityInspection

    for line in po.lines:
        # Sum received quantities from GRN lines
        received = (
            db.query(GoodsReceiptLine.qty_received)
            .join(GoodsReceiptLine.grn)  # type: ignore[attr-defined]
            .filter(
                GoodsReceiptLine.po_line_id == line.id,
            )
            .scalar()
        ) or 0

        line.qty_received_cumulative = received

    prev_hash = get_last_audit_hash(db, po.org_id)
    create_audit_entry(
        db=db,
        org_id=po.org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="po.cumulative_updated",
        entity_type="purchase_order",
        entity_id=str(po.id),
        before=None,
        after={"lines_updated": len(po.lines)},
        reason="Cumulative quantities recalculated from GRNs",
        prev_hash=prev_hash,
        hash_value="",
    )
    db.commit()
    db.refresh(po)
    return po


def _audit_po_status_change(
    db: Session,
    po: PurchaseOrder,
    prev_status: str,
    new_status: str,
    actor_id: Optional[UUID],
    reason: str,
) -> None:
    """Record an audit entry for a PO status change."""
    prev_hash = get_last_audit_hash(db, po.org_id)
    create_audit_entry(
        db=db,
        org_id=po.org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action=f"po.status_changed:{prev_status}_to_{new_status}",
        entity_type="purchase_order",
        entity_id=str(po.id),
        before={"status": prev_status},
        after={"status": new_status},
        reason=reason,
        prev_hash=prev_hash,
        hash_value="",
    )
