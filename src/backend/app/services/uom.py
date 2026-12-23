"""Unit of Measure conversion service with explicit conversion rules."""
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.audit import AuditLogCreate
from app.models.payment import UOMConversion
from app.services.audit import create_audit_entry, get_last_audit_hash

# Standard UOMs supported by the platform
SUPPORTED_UOMS = {
    "pieces", "kg", "tonnes", "metres", "litres", "boxes",
}


def create_uom_conversion(
    db: Session,
    org_id: UUID,
    from_uom: str,
    to_uom: str,
    conversion_factor: float,
    effective_from: date,
    effective_to: Optional[date] = None,
    actor_id: Optional[UUID] = None,
) -> UOMConversion:
    """Create a UOM conversion rule. Explicit — no implicit interchangeability."""
    from_uom = from_uom.lower().strip()
    to_uom = to_uom.lower().strip()

    if from_uom not in SUPPORTED_UOMS:
        raise ValueError(f"Unsupported from_uom: {from_uom}. Supported: {SUPPORTED_UOMS}")
    if to_uom not in SUPPORTED_UOMS:
        raise ValueError(f"Unsupported to_uom: {to_uom}. Supported: {SUPPORTED_UOMS}")
    if from_uom == to_uom:
        raise ValueError("from_uom and to_uom must be different")
    if conversion_factor <= 0:
        raise ValueError("Conversion factor must be positive")

    # Check for overlapping active conversions
    existing = (
        db.query(UOMConversion)
        .filter(
            UOMConversion.org_id == org_id,
            UOMConversion.from_uom == from_uom,
            UOMConversion.to_uom == to_uom,
        )
        .all()
    )
    for conv in existing:
        eff_to = conv.effective_to
        if eff_to is None or effective_from <= eff_to:
            raise ValueError(
                f"Overlapping conversion already exists: {from_uom} -> {to_uom} "
                f"effective from {conv.effective_from}"
            )

    conversion = UOMConversion(
        org_id=org_id,
        from_uom=from_uom,
        to_uom=to_uom,
        conversion_factor=float(conversion_factor),
        effective_from=effective_from,
        effective_to=effective_to,
    )
    db.add(conversion)

    # Audit
    prev_hash = get_last_audit_hash(db, org_id)
    create_audit_entry(
        db=db,
        org_id=org_id,
        actor_type="user",
        actor_id=str(actor_id) if actor_id else "system",
        action="uom_conversion.created",
        entity_type="uom_conversion",
        entity_id=str(conversion.id),
        before=None,
        after={
            "from_uom": from_uom,
            "to_uom": to_uom,
            "conversion_factor": conversion_factor,
            "effective_from": effective_from.isoformat(),
        },
        reason="UOM conversion rule created",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(conversion)
    return conversion


def convert_quantity(
    db: Session,
    org_id: UUID,
    from_uom: str,
    to_uom: str,
    quantity: float,
    effective_date: Optional[date] = None,
) -> Decimal:
    """Convert a quantity between UOMs using explicit conversion rules."""
    from datetime import date as date_type

    from_uom = from_uom.lower().strip()
    to_uom = to_uom.lower().strip()
    qty = Decimal(str(quantity))
    effective_date = effective_date or date_type.today()

    if from_uom == to_uom:
        return qty

    # Find active conversion rule
    conversion = (
        db.query(UOMConversion)
        .filter(
            UOMConversion.org_id == org_id,
            UOMConversion.from_uom == from_uom,
            UOMConversion.to_uom == to_uom,
        )
        .order_by(UOMConversion.effective_from.desc())
        .first()
    )

    if not conversion:
        raise ValueError(
            f"No conversion rule configured: {from_uom} -> {to_uom} for organization {org_id}"
        )

    if conversion.effective_to and effective_date > conversion.effective_to:
        raise ValueError(
            f"Conversion rule {from_uom} -> {to_uom} expired on {conversion.effective_to}"
        )

    factor = Decimal(str(conversion.conversion_factor))
    return qty * factor


def list_uom_conversions(
    db: Session,
    org_id: UUID,
) -> list[UOMConversion]:
    """List all UOM conversion rules for an organization."""
    return (
        db.query(UOMConversion)
        .filter(UOMConversion.org_id == org_id)
        .order_by(UOMConversion.from_uom, UOMConversion.to_uom)
        .all()
    )
