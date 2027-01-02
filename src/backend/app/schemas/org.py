"""Organization schemas."""
from datetime import datetime
from typing import Annotated, Any, List, Literal, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints


class OrganizationBase(BaseModel):
    slug: str
    name: str
    currency: str = "MYR"
    timezone: str = "Asia/Kuala_Lumpur"
    is_active: bool = True
    tax_id: Optional[str] = None


class OrganizationCreate(OrganizationBase):
    pass


Position = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class EmailAccountIn(BaseModel):
    host: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9.-]{3,255}$")]
    port: Literal[465, 587, 2525] = 587
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    password: Optional[str] = Field(default=None, max_length=500)  # None keeps the saved one
    from_email: EmailStr


class OrganizationUpdate(BaseModel):
    name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]] = None
    currency: Optional[str] = None
    timezone: Optional[str] = None
    is_active: Optional[bool] = None
    tax_id: Optional[str] = None
    positions: Optional[List[Position]] = Field(default=None, max_length=50)


class OrganizationRead(OrganizationBase):
    id: UUID
    positions: Optional[List[str]] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
