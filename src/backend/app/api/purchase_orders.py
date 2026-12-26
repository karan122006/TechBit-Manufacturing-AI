"""Purchase order routes."""
from datetime import date
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.supplier import Supplier
from app.models.purchase_order import (
    PO_STATUS_CLOSED, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_FULFILLED, PO_STATUS_ISSUED, PO_STATUS_PARTIAL,
    PurchaseOrder, PurchaseOrderLine,
)
from app.schemas.purchase_order import (
    PurchaseOrderCreate, PurchaseOrderRead, PurchaseOrderUpdate,
    PurchaseOrderLineCreate, PurchaseOrderLineRead,
)
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.purchase_order import (
    cancel_purchase_order, close_purchase_order, create_purchase_order,
    get_purchase_order, issue_purchase_order, list_purchase_orders,
    update_purchase_order, update_po_cumulative_quantities,
)

router = APIRouter(prefix="/purchase-orders", tags=["purchase-orders"])


@router.post("/", response_model=PurchaseOrderRead, status_code=status.HTTP_201_CREATED)
def create_po(
    po_in: PurchaseOrderCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a new purchase order with line items."""
    if not db.query(Supplier).filter(Supplier.id == po_in.supplier_id, Supplier.org_id == current_org_id).first():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found")
    if db.query(PurchaseOrder).filter(PurchaseOrder.org_id == current_org_id, PurchaseOrder.po_number == po_in.po_number).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Purchase order {po_in.po_number} already exists")
    po = create_purchase_order(
        db=db,
        org_id=current_org_id,
        supplier_id=po_in.supplier_id,
        po_number=po_in.po_number,
        ordered_at=po_in.ordered_at,
        currency=po_in.currency,
        total_amount=po_in.total_amount,
        delivery_date=po_in.delivery_date,
        payment_terms=po_in.payment_terms,
        is_blanket=po_in.is_blanket,
        actor_id=current_user.id,
        lines=[
            {
                "description": ln.description,
                "sku": ln.sku,
                "supplier_item_code": getattr(ln, "supplier_item_code", None),
                "qty_ordered": ln.qty_ordered,
                "uom": ln.uom,
                "unit_price": ln.unit_price,
                "amount": ln.amount,
            }
            for ln in po_in.lines
        ],
    )
    return po


@router.get("/", response_model=List[PurchaseOrderRead])
def list_pos(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
    status: Optional[str] = None,
    supplier_id: Optional[UUID] = None,
):
    """List purchase orders for the current organization."""
    return list_purchase_orders(db, current_org_id, status=status, supplier_id=supplier_id)


@router.get("/{po_id}", response_model=PurchaseOrderRead)
def get_po(
    po_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get a purchase order by ID."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    return po


@router.put("/{po_id}", response_model=PurchaseOrderRead)
def update_po(
    po_id: UUID,
    po_in: PurchaseOrderUpdate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Update purchase order fields."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    update_data = po_in.model_dump(exclude_unset=True)
    return update_purchase_order(db, po, update_data, actor_id=current_user.id)


@router.post("/{po_id}/issue", response_model=PurchaseOrderRead)
def issue_po(
    po_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Issue a PO (transition from draft to issued)."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    return issue_purchase_order(db, po, actor_id=current_user.id)


@router.post("/{po_id}/cancel", response_model=PurchaseOrderRead)
def cancel_po(
    po_id: UUID,
    reason: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Cancel a purchase order."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    return cancel_purchase_order(db, po, actor_id=current_user.id, reason=reason)


@router.post("/{po_id}/close", response_model=PurchaseOrderRead)
def close_po(
    po_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Close a purchase order."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    return close_purchase_order(db, po, actor_id=current_user.id)


@router.post("/{po_id}/recalculate", response_model=PurchaseOrderRead)
def recalculate_po(
    po_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Recalculate PO cumulative quantities from GRNs."""
    po = get_purchase_order(db, po_id, current_org_id)
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found",
        )
    return update_po_cumulative_quantities(db, po, actor_id=current_user.id)
