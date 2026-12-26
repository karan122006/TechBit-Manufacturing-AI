"""Supplier schemas."""
from datetime import datetime
from typing import Any, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class SupplierBase(BaseModel):
    display_name: str
    legal_name: Optional[str] = None
    accounting_code: Optional[str] = None
    tax_id: Optional[str] = None
    sst_number: Optional[str] = None
    gstin_number: Optional[str] = None
    msme_status: Optional[str] = "standard"
    contact_email: Optional[str] = None
    bank_last4: Optional[str] = None
    bank_fingerprint: Optional[str] = None
    w9_on_file: bool = False
    is_active: bool = True


class SupplierCreate(SupplierBase):
    bank_account: Optional[str] = None


class SupplierUpdate(BaseModel):
    display_name: Optional[str] = None
    legal_name: Optional[str] = None
    accounting_code: Optional[str] = None
    tax_id: Optional[str] = None
    sst_number: Optional[str] = None
    gstin_number: Optional[str] = None
    msme_status: Optional[str] = None
    contact_email: Optional[str] = None
    bank_last4: Optional[str] = None
    bank_fingerprint: Optional[str] = None
    bank_account: Optional[str] = None
    w9_on_file: Optional[bool] = None
    is_active: Optional[bool] = None


class SupplierRead(SupplierBase):
    id: UUID
    org_id: UUID
    bank_fingerprint: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
