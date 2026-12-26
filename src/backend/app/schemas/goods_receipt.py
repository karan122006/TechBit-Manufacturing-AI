"""Goods receipt and quality inspection schemas."""
from datetime import date, datetime
from typing import Annotated, Any, List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class GoodsReceiptLineBase(BaseModel):
    po_line_id: UUID
    qty_received: float = Field(..., gt=0)
    uom: str


class GoodsReceiptLineCreate(GoodsReceiptLineBase):
    pass


class GoodsReceiptLineRead(GoodsReceiptLineBase):
    id: UUID
    grn_id: UUID

    model_config = ConfigDict(from_attributes=True)


class QualityInspectionBase(BaseModel):
    grn_line_id: UUID
    qty_inspected: float = Field(..., gt=0)
    qty_accepted: float = 0.0
    qty_rejected: float = 0.0
    qty_pending: float = 0.0
    rejection_reason: Optional[str] = None
    inspection_date: Optional[date] = None
    inspected_by: Optional[UUID] = None
    notes: Optional[str] = None
    attachment_path: Optional[str] = None


class QualityInspectionCreate(QualityInspectionBase):
    qty_accepted: float = Field(default=0.0, ge=0)
    qty_rejected: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _adds_up(self):
        if self.qty_accepted + self.qty_rejected > self.qty_inspected + 1e-6:
            raise ValueError("Accepted and rejected together cannot be more than what was inspected")
        return self


class QualityInspectionRead(QualityInspectionBase):
    id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class GoodsReceiptBase(BaseModel):
    po_id: UUID
    grn_number: str
    received_at: datetime
    received_by: Optional[UUID] = None
    delivery_reference: Optional[str] = None
    warehouse_reference: Optional[str] = None
    source: str = "manual"
    attachment_path: Optional[str] = None


class GoodsReceiptCreate(GoodsReceiptBase):
    grn_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    lines: List[GoodsReceiptLineCreate] = []


class GoodsReceiptUpdate(BaseModel):
    delivery_reference: Optional[str] = None
    warehouse_reference: Optional[str] = None


class GoodsReceiptRead(GoodsReceiptBase):
    id: UUID
    org_id: UUID
    created_at: datetime
    updated_at: datetime
    lines: List[GoodsReceiptLineRead] = []

    model_config = ConfigDict(from_attributes=True)
