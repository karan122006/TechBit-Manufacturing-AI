"""Goods receipt routes."""
from datetime import datetime
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.goods_receipt import GoodsReceipt, QualityInspection
from app.schemas.goods_receipt import (
    GoodsReceiptCreate, GoodsReceiptRead, GoodsReceiptUpdate,
    GoodsReceiptLineCreate, GoodsReceiptLineRead,
    QualityInspectionCreate, QualityInspectionRead,
)
from app.services.goods_receipt import (
    create_goods_receipt, create_quality_inspection,
    get_goods_receipt, get_quality_inspections_for_grn_line,
    list_goods_receipts, update_po_cumulative_from_grn,
)
from app.services.purchase_order import get_purchase_order

router = APIRouter(prefix="/goods-receipts", tags=["goods-receipts"])


@router.post("/", response_model=GoodsReceiptRead, status_code=status.HTTP_201_CREATED)
def create_grn(
    grn_in: GoodsReceiptCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a new goods receipt against a PO."""
    # Verify PO exists
    po = get_purchase_order(db, grn_in.po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )

    if db.query(GoodsReceipt).filter(GoodsReceipt.org_id == current_org_id, GoodsReceipt.grn_number == grn_in.grn_number).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Goods receipt {grn_in.grn_number} already exists")

    grn = create_goods_receipt(
        db=db,
        org_id=current_org_id,
        po_id=grn_in.po_id,
        grn_number=grn_in.grn_number,
        received_at=grn_in.received_at,
        received_by=current_user.id,
        delivery_reference=grn_in.delivery_reference,
        warehouse_reference=grn_in.warehouse_reference,
        source=grn_in.source,
        attachment_path=grn_in.attachment_path,
        actor_id=current_user.id,
        lines=[
            {
                "po_line_id": ln.po_line_id,
                "qty_received": ln.qty_received,
                "uom": ln.uom,
            }
            for ln in grn_in.lines
        ],
    )
    # Update PO cumulative quantities
    update_po_cumulative_from_grn(db, po, actor_id=current_user.id)
    return grn


@router.get("/", response_model=List[GoodsReceiptRead])
def list_grns(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
    po_id: Optional[UUID] = None,
):
    """List goods receipts for the current organization."""
    return list_goods_receipts(db, current_org_id, po_id=po_id)


@router.get("/{grn_id}", response_model=GoodsReceiptRead)
def get_grn(
    grn_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get a goods receipt by ID."""
    grn = get_goods_receipt(db, grn_id, current_org_id)
    if not grn:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Goods receipt not found",
        )
    return grn


@router.post("/{grn_id}/quality-inspections", response_model=QualityInspectionRead, status_code=status.HTTP_201_CREATED)
def create_quality_inspection_route(
    grn_id: UUID,
    inspection_in: QualityInspectionCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a quality inspection for a GRN line."""
    from app.models.goods_receipt import GoodsReceiptLine
    line = (
        db.query(GoodsReceiptLine)
        .join(GoodsReceipt, GoodsReceiptLine.grn_id == GoodsReceipt.id)
        .filter(
            GoodsReceiptLine.id == inspection_in.grn_line_id,
            GoodsReceipt.org_id == current_org_id,
        )
        .first()
    )
    if not line:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="GRN line not found",
        )

    return create_quality_inspection(
        db=db,
        grn_line_id=inspection_in.grn_line_id,
        qty_inspected=inspection_in.qty_inspected,
        qty_accepted=inspection_in.qty_accepted,
        qty_rejected=inspection_in.qty_rejected,
        qty_pending=inspection_in.qty_pending,
        rejection_reason=inspection_in.rejection_reason,
        inspection_date=inspection_in.inspection_date,
        inspected_by=current_user.id,
        notes=inspection_in.notes,
        attachment_path=inspection_in.attachment_path,
        actor_id=current_user.id,
    )


@router.get("/grn-lines/{grn_line_id}/quality-inspections", response_model=List[QualityInspectionRead])
def list_quality_inspections(
    grn_line_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List all quality inspections for a GRN line of this company (historical, no overwrites)."""
    from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine

    owned = (
        db.query(GoodsReceiptLine.id)
        .join(GoodsReceipt, GoodsReceiptLine.grn_id == GoodsReceipt.id)
        .filter(GoodsReceiptLine.id == grn_line_id, GoodsReceipt.org_id == current_org_id)
        .first()
    )
    if owned is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GRN line not found")
    return get_quality_inspections_for_grn_line(db, grn_line_id, current_org_id)
