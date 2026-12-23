"""Shared helpers for idempotent open-exception management (no service circular imports)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionRecord

NON_TERMINAL_EXCLUDED = ("resolved", "rejected")


def get_unresolved_exceptions(db: Session, invoice_id: UUID) -> list[ExceptionRecord]:
    """All exceptions on an invoice that are not in a terminal (resolved/rejected) state."""
    return (
        db.query(ExceptionRecord)
        .filter(
            ExceptionRecord.invoice_id == invoice_id,
            ExceptionRecord.status.notin_(NON_TERMINAL_EXCLUDED),
        )
        .all()
    )


def upsert_open_exception(
    db: Session,
    org_id: UUID,
    invoice_id: UUID,
    exc_type: str,
    reason: str,
    amount_at_risk: Decimal | float | int = Decimal("0"),
    assigned_role: str = "manager",
    recommended_resolution: Optional[str] = None,
    overwrite_reason: bool = True,
) -> ExceptionRecord:
    """Create an open exception of exc_type, or update an existing non-terminal one of that type.

    Prevents duplicate open exceptions for the same condition on repeated processing.
    """
    existing = (
        db.query(ExceptionRecord)
        .filter(
            ExceptionRecord.invoice_id == invoice_id,
            ExceptionRecord.type == exc_type,
            ExceptionRecord.status.notin_(NON_TERMINAL_EXCLUDED),
        )
        .order_by(ExceptionRecord.created_at.desc())
        .first()
    )
    risk = Decimal(str(amount_at_risk or 0)).quantize(Decimal("0.01"))
    now = datetime.now(timezone.utc)
    if existing is not None:
        if overwrite_reason:
            existing.reason = reason
        existing.amount_at_risk = float(risk)
        if assigned_role:
            existing.assigned_role = assigned_role
        if recommended_resolution is not None:
            existing.recommended_resolution = recommended_resolution
        db.add(existing)
        db.flush()
        return existing

    exc = ExceptionRecord(
        org_id=org_id,
        invoice_id=invoice_id,
        type=exc_type,
        status="open",
        amount_at_risk=float(risk),
        reason=reason,
        recommended_resolution=recommended_resolution,
        assigned_role=assigned_role,
        sla_due_at=now + timedelta(hours=24),
    )
    db.add(exc)
    db.flush()
    return exc
