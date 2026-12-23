"""Audit log schemas."""
from datetime import datetime
from typing import Any, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class AuditLogRead(BaseModel):
    id: int
    org_id: UUID
    at: datetime
    actor_type: str
    actor_id: Optional[str] = None
    action: str
    entity_type: str
    entity_id: str
    before: Optional[str] = None
    after: Optional[str] = None
    reason: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
