"""Supplier management routes."""
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.supplier import Supplier
from app.schemas.supplier import SupplierCreate, SupplierRead, SupplierUpdate

router = APIRouter(prefix="/suppliers", tags=["suppliers"])


@router.post("/", response_model=SupplierRead, status_code=status.HTTP_201_CREATED)
def create_supplier(
    supplier_in: SupplierCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a new supplier in the current organization."""
    bank_fp = supplier_in.bank_fingerprint
    bank_last4 = supplier_in.bank_last4
    if supplier_in.bank_account:
        from app.services.supplier_identity import compute_bank_fingerprint
        import re as _re
        bank_fp = bank_fp or compute_bank_fingerprint(supplier_in.bank_account)
        digits = _re.sub(r"\D", "", supplier_in.bank_account)
        if not bank_last4 and len(digits) >= 4:
            bank_last4 = digits[-4:]
    supplier = Supplier(
        org_id=current_org_id,
        display_name=supplier_in.display_name,
        legal_name=supplier_in.legal_name,
        tax_id=supplier_in.tax_id,
        sst_number=supplier_in.sst_number,
        gstin_number=supplier_in.gstin_number,
        msme_status=supplier_in.msme_status,
        contact_email=supplier_in.contact_email,
        bank_last4=bank_last4,
        bank_fingerprint=bank_fp,
        w9_on_file=supplier_in.w9_on_file,
        is_active=supplier_in.is_active,
    )
    db.add(supplier)
    db.commit()
    db.refresh(supplier)
    return supplier


@router.get("/", response_model=List[SupplierRead])
def list_suppliers(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List suppliers in the current organization."""
    suppliers = (
        db.query(Supplier)
        .filter(Supplier.org_id == current_org_id)
        .all()
    )
    return suppliers


@router.get("/{supplier_id}", response_model=SupplierRead)
def get_supplier(
    supplier_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get supplier details (must be in same org)."""
    supplier = (
        db.query(Supplier)
        .filter(
            Supplier.id == supplier_id,
            Supplier.org_id == current_org_id,
        )
        .first()
    )
    if not supplier:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier not found",
        )
    return supplier


@router.put("/{supplier_id}", response_model=SupplierRead)
def update_supplier(
    supplier_id: UUID,
    supplier_in: SupplierUpdate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Update supplier details."""
    supplier = (
        db.query(Supplier)
        .filter(
            Supplier.id == supplier_id,
            Supplier.org_id == current_org_id,
        )
        .first()
    )
    if not supplier:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier not found",
        )
    update_data = supplier_in.model_dump(exclude_unset=True)
    if "bank_account" in update_data:
        acct = update_data.pop("bank_account")
        if acct:
            import re as _re
            from app.services.supplier_identity import compute_bank_fingerprint
            digits = _re.sub(r"\D", "", str(acct))
            update_data["bank_fingerprint"] = compute_bank_fingerprint(digits)
            update_data["bank_last4"] = digits[-4:] if len(digits) >= 4 else None
    for field, value in update_data.items():
        setattr(supplier, field, value)
    db.commit()
    db.refresh(supplier)
    return supplier
