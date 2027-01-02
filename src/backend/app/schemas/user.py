"""User and auth schemas."""
from datetime import datetime
from typing import Annotated, Any, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints


class UserBase(BaseModel):
    email: EmailStr
    full_name: str
    role: str = "clerk"
    position: Optional[str] = None
    is_active: bool = True


class UserCreate(UserBase):
    password: str


class UserUpdate(BaseModel):
    full_name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]] = None
    role: Optional[str] = None
    position: Optional[str] = Field(default=None, max_length=100)
    is_active: Optional[bool] = None


class UserRead(UserBase):
    id: UUID
    invited: bool = False  # added, but has not chosen a password yet
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserMembershipBase(BaseModel):
    user_id: UUID
    org_id: UUID
    role: str = "clerk"


class UserMembershipCreate(UserMembershipBase):
    pass


class UserMembershipRead(UserMembershipBase):
    id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    user_id: Optional[UUID] = None
    org_id: Optional[UUID] = None
