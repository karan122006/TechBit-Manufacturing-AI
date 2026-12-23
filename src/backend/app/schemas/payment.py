"""Payment and policy schemas."""
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class PaymentRecordBase(BaseModel):
    invoice_id: UUID
    amount: Decimal
    currency: str = "MYR"
    payment_date: date
    status: str = "scheduled"
    method: Optional[str] = None
    reference: Optional[str] = None


class PaymentRecordCreate(PaymentRecordBase):
    pass


class PaymentRecordRead(PaymentRecordBase):
    id: UUID
    created_by: Optional[UUID] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TolerancePolicyBase(BaseModel):
    pct: float = 0.02
    abs_amount: Decimal = Decimal("25.00")


class TolerancePolicyCreate(TolerancePolicyBase):
    pass


class TolerancePolicyRead(TolerancePolicyBase):
    id: UUID
    org_id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UOMConversionBase(BaseModel):
    from_uom: str
    to_uom: str
    conversion_factor: float
    effective_from: date
    effective_to: Optional[date] = None


class UOMConversionCreate(UOMConversionBase):
    pass


class UOMConversionRead(UOMConversionBase):
    id: UUID
    org_id: UUID

    model_config = ConfigDict(from_attributes=True)
