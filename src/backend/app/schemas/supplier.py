"""Supplier schemas."""
from datetime import datetime
from typing import Annotated, Any, Optional
from uuid import UUID
from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, StringConstraints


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


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
ContactEmail = Annotated[Optional[EmailStr], BeforeValidator(lambda v: v or None)]  # an empty box means none


class SupplierCreate(SupplierBase):
    display_name: Name
    contact_email: ContactEmail = None
    bank_account: Optional[str] = None


class SupplierUpdate(BaseModel):
    display_name: Optional[Name] = None
    legal_name: Optional[str] = None
    accounting_code: Optional[str] = None
    tax_id: Optional[str] = None
    sst_number: Optional[str] = None
    gstin_number: Optional[str] = None
    msme_status: Optional[str] = None
    contact_email: ContactEmail = None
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
