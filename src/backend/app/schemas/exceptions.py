"""Exception and approval schemas."""
from datetime import datetime
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class ExceptionRecordBase(BaseModel):
    invoice_id: UUID
    type: str
    status: str = "open"
    amount_at_risk: Decimal = Decimal("0")
    reason: str
    recommended_resolution: Optional[str] = None
    assigned_to: Optional[UUID] = None
    assigned_role: Optional[str] = None


class ExceptionRecordCreate(ExceptionRecordBase):
    pass


class ExceptionRecordUpdate(BaseModel):
    status: Optional[str] = None
    recommended_resolution: Optional[str] = None
    assigned_to: Optional[UUID] = None
    assigned_role: Optional[str] = None


class ExceptionRecordRead(ExceptionRecordBase):
    id: UUID
    org_id: UUID
    sla_due_at: datetime
    resolved_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ExceptionActionBase(BaseModel):
    action: str
    actor_id: UUID
    actor_role: str
    comment: Optional[str] = None
    pay_amount: Optional[Decimal] = None
    hold_amount: Optional[Decimal] = None


class ExceptionActionCreate(ExceptionActionBase):
    pass


class ExceptionActionRead(ExceptionActionBase):
    id: UUID
    exception_id: UUID
    decided_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ApprovalBase(BaseModel):
    exception_id: UUID
    action: str
    pay_amount: Optional[Decimal] = None
    hold_amount: Optional[Decimal] = None
    comment: Optional[str] = None


class ApprovalCreate(ApprovalBase):
    pass


class ApprovalRead(ApprovalBase):
    id: UUID
    org_id: UUID
    actor_id: UUID
    decided_at: datetime

    model_config = ConfigDict(from_attributes=True)
