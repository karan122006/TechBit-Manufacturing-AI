"""Invoice and document schemas."""
from datetime import date, datetime
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class DocumentBase(BaseModel):
    channel: str = "upload"
    storage_path: str
    sha256: str
    mime: str
    page_count: Optional[int] = None
    phash: Optional[str] = None
    original_filename: Optional[str] = None


class DocumentCreate(DocumentBase):
    pass


class DocumentRead(DocumentBase):
    id: UUID
    org_id: UUID
    received_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InvoiceLineBase(BaseModel):
    line_no: int
    description: str
    sku: Optional[str] = None
    item_id: Optional[UUID] = None
    qty: Optional[float] = None
    uom: Optional[str] = None
    unit_price: Optional[Decimal] = None
    amount: Optional[Decimal] = None


class InvoiceLineCreate(InvoiceLineBase):
    pass


class InvoiceLineRead(InvoiceLineBase):
    id: UUID
    invoice_id: Optional[UUID] = None
    po_line_id: Optional[UUID] = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceFieldBase(BaseModel):
    field: str
    value: Optional[str] = None
    confidence: float
    raw_confidence: Optional[float] = None
    bbox: Optional[str] = None
    source: str = "rule"
    validation_status: str = "pending"


class InvoiceFieldCreate(InvoiceFieldBase):
    pass


class InvoiceFieldRead(InvoiceFieldBase):
    id: UUID
    invoice_id: Optional[UUID] = None
    version: int = 1
    set_by: Optional[UUID] = None
    set_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceBase(BaseModel):
    supplier_id: Optional[UUID] = None
    po_id: Optional[UUID] = None
    invoice_number: str
    invoice_number_norm: Optional[str] = None
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    payment_terms: Optional[str] = None
    myinvois_uid: Optional[str] = None
    currency: str = "MYR"
    subtotal: Optional[Decimal] = None
    tax: Decimal = Decimal("0")
    freight: Decimal = Decimal("0")
    total: Optional[Decimal] = None


class InvoiceCreate(InvoiceBase):
    document_id: UUID
    lines: List[InvoiceLineCreate] = []
    fields: List[InvoiceFieldCreate] = []


class InvoiceUpdate(BaseModel):
    supplier_id: Optional[UUID] = None
    po_id: Optional[UUID] = None
    status: Optional[str] = None
    total: Optional[Decimal] = None


class InvoiceRead(InvoiceBase):
    id: UUID
    org_id: UUID
    document_id: UUID
    status: str
    doc_confidence: Optional[float] = None
    gate_passed: bool = False
    duplicate_of: Optional[UUID] = None
    touchless: bool = False
    human_touches: int = 0
    lines: List[InvoiceLineRead] = []
    fields: List[InvoiceFieldRead] = []

    model_config = ConfigDict(from_attributes=True)
