"""Purchase order schemas."""
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class PurchaseOrderLineBase(BaseModel):
    line_no: int
    item_id: Optional[UUID] = None
    description: str
    sku: Optional[str] = None
    supplier_item_code: Optional[str] = None
    qty_ordered: Decimal
    uom: str
    unit_price: Decimal
    amount: Decimal


class PurchaseOrderLineCreate(PurchaseOrderLineBase):
    qty_ordered: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)


class PurchaseOrderLineRead(PurchaseOrderLineBase):
    id: UUID
    po_id: UUID
    qty_received_cumulative: Decimal = 0.0
    qty_invoiced_cumulative: Decimal = 0.0
    qty_accepted_cumulative: Decimal = 0.0
    qty_rejected_cumulative: Decimal = 0.0

    model_config = ConfigDict(from_attributes=True)


class PurchaseOrderBase(BaseModel):
    supplier_id: UUID
    po_number: str
    status: str = "draft"
    ordered_at: date
    delivery_date: Optional[date] = None
    payment_terms: Optional[str] = None
    currency: str = "MYR"
    total_amount: Decimal
    is_blanket: bool = False


class PurchaseOrderCreate(PurchaseOrderBase):
    po_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    total_amount: Decimal = Field(ge=0)
    lines: List[PurchaseOrderLineCreate] = []


class PurchaseOrderUpdate(BaseModel):
    status: Optional[str] = None
    delivery_date: Optional[date] = None
    payment_terms: Optional[str] = None
    total_amount: Optional[Decimal] = None


class PurchaseOrderRead(PurchaseOrderBase):
    id: UUID
    org_id: UUID
    created_at: datetime
    updated_at: datetime
    lines: List[PurchaseOrderLineRead] = []

    model_config = ConfigDict(from_attributes=True)
