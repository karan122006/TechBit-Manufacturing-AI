"""Unit of Measure conversion routes."""
from datetime import date
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.payment import UOMConversion
from app.schemas.payment import (
    UOMConversionCreate, UOMConversionRead,
)
from app.services.uom import (
    SUPPORTED_UOMS, convert_quantity, create_uom_conversion,
    list_uom_conversions,
)

router = APIRouter(prefix="/uom", tags=["uom"])


@router.get("/supported", response_model=List[str])
def list_supported_uoms():
    """Get list of supported units of measure."""
    return sorted(SUPPORTED_UOMS)


@router.post("/conversions", response_model=UOMConversionRead, status_code=status.HTTP_201_CREATED)
def create_conversion(
    conversion_in: UOMConversionCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a UOM conversion rule."""
    return create_uom_conversion(
        db=db,
        org_id=current_org_id,
        from_uom=conversion_in.from_uom,
        to_uom=conversion_in.to_uom,
        conversion_factor=conversion_in.conversion_factor,
        effective_from=conversion_in.effective_from,
        effective_to=conversion_in.effective_to,
        actor_id=current_user.id,
    )


@router.get("/conversions", response_model=List[UOMConversionRead])
def list_conversions(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List UOM conversion rules for the current organization."""
    return list_uom_conversions(db, current_org_id)


@router.get("/convert")
def convert_uom(
    from_uom: str,
    to_uom: str,
    quantity: float,
    effective_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Convert a quantity between UOMs."""
    try:
        result = convert_quantity(
            db=db,
            org_id=current_org_id,
            from_uom=from_uom,
            to_uom=to_uom,
            quantity=quantity,
            effective_date=effective_date,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    return {
        "from_uom": from_uom.lower(),
        "to_uom": to_uom.lower(),
        "original_quantity": quantity,
        "converted_quantity": float(result),
        "conversion_factor": None,
    }
