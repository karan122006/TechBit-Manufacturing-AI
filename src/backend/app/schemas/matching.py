"""Matching result schemas."""
from datetime import datetime
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class MatchLineResultBase(BaseModel):
    invoice_line_id: UUID
    po_line_id: Optional[UUID] = None
    grn_qty: Optional[Decimal] = None
    accepted_qty: Optional[Decimal] = None
    expected_unit_price: Optional[Decimal] = None
    expected_source: Optional[str] = None
    expected_amount: Optional[Decimal] = None
    delta_amount: Optional[Decimal] = None
    delta_pct: Optional[Decimal] = None
    allowed_amount: Optional[Decimal] = None
    verdict: str
    hold_amount: Decimal = Decimal('0')
    note: Optional[str] = None


class MatchLineResultRead(MatchLineResultBase):
    id: UUID
    match_result_id: UUID

    model_config = ConfigDict(from_attributes=True)


class MatchResultBase(BaseModel):
    invoice_id: UUID
    verdict: str
    tolerance_pct: Decimal
    tolerance_abs: Decimal
    expected_total: Decimal
    total_delta: Decimal
    amount_at_risk: Decimal = Decimal('0')
    lines_verified: int = 0
    lines_total: int = 0


class MatchResultRead(MatchResultBase):
    id: UUID
    computed_at: datetime
    lines: List[MatchLineResultRead] = []

    model_config = ConfigDict(from_attributes=True)
