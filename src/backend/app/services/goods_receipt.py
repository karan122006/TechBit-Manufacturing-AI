"""Goods receipt service with audit logging and cumulative tracking."""
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.audit import AuditLogCreate
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.services.audit import create_audit_entry, get_last_audit_hash


def create_goods_receipt(
    db: Session,
    org_id: UUID,
    po_id: UUID,
    grn_number: str,
    received_at: datetime,
    received_by: Optional[UUID] = None,
    delivery_reference: Optional[str] = None,
    warehouse_reference: Optional[str] = None,
    source: str = "manual",
    attachment_path: Optional[str] = None,
    actor_id: Optional[UUID] = None,
    lines: Optional[list[dict]] = None,
) -> GoodsReceipt:
    """Create a new goods receipt with line items and audit trail."""
    # Verify PO exists and belongs to org
    po = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.id == po_id, PurchaseOrder.org_id == org_id)
        .first()
    )
    if not po:
        raise ValueError(f"Purchase order {po_id} not found in organization {org_id}")
    if po.status == "cancelled":
        raise ValueError("Cannot create GRN against a cancelled purchase order.")

    grn = GoodsReceipt(
        org_id=org_id,
        po_id=po_id,
        grn_number=grn_number,
        received_at=received_at,
        received_by=received_by,
        delivery_reference=delivery_reference,
        warehouse_reference=warehouse_reference,
        source=source,
        attachment_path=attachment_path,
    )
    db.add(grn)
    db.flush()

    # Add lines if provided
    if lines:
        for line_data in lines:
            po_line_id = line_data["po_line_id"]
            qty_received = line_data["qty_received"]
            uom = line_data["uom"]

            # Verify PO line exists and belongs to this PO
            po_line = (
                db.query(PurchaseOrderLine)
                .filter(
                    PurchaseOrderLine.id == po_line_id,
                    PurchaseOrderLine.po_id == po_id,
                )
                .first()
            )
            if not po_line:
                raise ValueError(f"PO line {po_line_id} not found on PO {po_id}")

            grn_line = GoodsReceiptLine(
                grn_id=grn.id,
                po_line_id=po_line_id,
                qty_received=qty_received,
                uom=uom,
            )
            db.add(grn_line)

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="grn.created",
        entity_type="goods_receipt",
        entity_id=str(grn.id),
        before=None,
        after={
            "grn_number": grn_number,
            "po_id": str(po_id),
            "received_at": received_at.isoformat(),
            "warehouse_reference": warehouse_reference,
        },
        reason="Goods receipt created",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(grn)
    return grn


def get_goods_receipt(db: Session, grn_id: UUID, org_id: UUID) -> Optional[GoodsReceipt]:
    """Get a GRN by ID within an organization."""
    return (
        db.query(GoodsReceipt)
        .filter(GoodsReceipt.id == grn_id, GoodsReceipt.org_id == org_id)
        .first()
    )


def list_goods_receipts(
    db: Session,
    org_id: UUID,
    po_id: Optional[UUID] = None,
) -> list[GoodsReceipt]:
    """List GRNs for an organization with optional PO filter."""
    query = db.query(GoodsReceipt).filter(GoodsReceipt.org_id == org_id)
    if po_id:
        query = query.filter(GoodsReceipt.po_id == po_id)
    return query.all()


def create_quality_inspection(
    db: Session,
    grn_line_id: UUID,
    qty_inspected: float,
    qty_accepted: float = 0.0,
    qty_rejected: float = 0.0,
    qty_pending: float = 0.0,
    rejection_reason: Optional[str] = None,
    inspection_date: Optional[date] = None,
    inspected_by: Optional[UUID] = None,
    notes: Optional[str] = None,
    attachment_path: Optional[str] = None,
    actor_id: Optional[UUID] = None,
) -> QualityInspection:
    """Create a quality inspection record with quantity balance enforcement."""
    from datetime import date as date_type

    # Verify GRN line exists
    grn_line = (
        db.query(GoodsReceiptLine)
        .filter(GoodsReceiptLine.id == grn_line_id)
        .first()
    )
    if not grn_line:
        raise ValueError(f"GRN line {grn_line_id} not found")

    # Enforce: qty_inspected = qty_accepted + qty_rejected + qty_pending
    inspected = Decimal(str(qty_inspected))
    accepted = Decimal(str(qty_accepted))
    rejected = Decimal(str(qty_rejected))
    pending = Decimal(str(qty_pending))

    if inspected != (accepted + rejected + pending):
        raise ValueError(
            f"Quantity balance failed: inspected={inspected}, "
            f"accepted={accepted}, rejected={rejected}, pending={pending}. "
            f"Must have: inspected = accepted + rejected + pending"
        )

    inspection = QualityInspection(
        grn_line_id=grn_line_id,
        qty_inspected=qty_inspected,
        qty_accepted=qty_accepted,
        qty_rejected=qty_rejected,
        qty_pending=qty_pending,
        rejection_reason=rejection_reason,
        inspection_date=inspection_date,
        inspected_by=inspected_by,
        notes=notes,
        attachment_path=attachment_path,
    )
    db.add(inspection)
    db.flush()

    # Audit
    # Get org_id from the GRN line through its GRN
    grn = db.query(GoodsReceipt).filter(GoodsReceipt.id == grn_line.grn_id).first()
    org_id = grn.org_id if grn else None

    prev_hash = get_last_audit_hash(db, org_id) if org_id else None
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="quality_inspection.created",
        entity_type="quality_inspection",
        entity_id=str(inspection.id),
        before=None,
        after={
            "grn_line_id": str(grn_line_id),
            "qty_inspected": qty_inspected,
            "qty_accepted": qty_accepted,
            "qty_rejected": qty_rejected,
            "qty_pending": qty_pending,
            "rejection_reason": rejection_reason,
        },
        reason="Quality inspection recorded",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(inspection)
    return inspection


def get_quality_inspections_for_grn_line(
    db: Session, grn_line_id: UUID, org_id: UUID
) -> list[QualityInspection]:
    """Get all quality inspections for a GRN line (historical, no overwrites)."""
    return (
        db.query(QualityInspection)
        .join(GoodsReceiptLine, QualityInspection.grn_line_id == GoodsReceiptLine.id)
        .join(GoodsReceipt, GoodsReceiptLine.grn_id == GoodsReceipt.id)
        .filter(
            GoodsReceiptLine.id == grn_line_id,
            GoodsReceipt.org_id == org_id,
        )
        .order_by(QualityInspection.inspection_date)
        .all()
    )


def update_po_cumulative_from_grn(
    db: Session,
    po: PurchaseOrder,
    actor_id: Optional[UUID] = None,
) -> PurchaseOrder:
    """Recalculate PO line cumulative quantities from all GRNs."""
    from sqlalchemy import func

    for line in po.lines:
        # Sum all GRN line quantities for this PO line
        result = (
            db.query(func.sum(GoodsReceiptLine.qty_received))
            .join(GoodsReceipt, GoodsReceiptLine.grn_id == GoodsReceipt.id)
            .filter(
                GoodsReceiptLine.po_line_id == line.id,
                GoodsReceipt.org_id == po.org_id,
            )
            .scalar()
        )
        line.qty_received_cumulative = float(result or 0)

    prev_hash = get_last_audit_hash(db, po.org_id)
    create_audit_entry(
        db=db,
        org_id=po.org_id,
        actor_type="system",
        actor_id=str(actor_id) if actor_id else "system",
        action="po.cumulative_updated_from_grn",
        entity_type="purchase_order",
        entity_id=str(po.id),
        before=None,
        after={"lines_updated": len(po.lines)},
        reason="PO cumulative quantities updated from GRNs",
        prev_hash=prev_hash,
        hash_value="",
    )
    db.commit()
    db.refresh(po)
    return po
