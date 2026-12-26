"""Matching engine routes (Phase 3A)."""
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.invoice import Invoice
from app.models.matching import MatchLineResult, MatchResult
from app.models.payment import TolerancePolicy
from app.schemas.matching import MatchResultRead, MatchLineResultRead
from app.schemas.payment import TolerancePolicyCreate, TolerancePolicyRead
from app.services.money_format import money_str
from app.services.matching import (
    check_duplicate_invoice,
    generate_exceptions_from_match,
    get_tolerance_policy,
    match_invoice,
)

router = APIRouter(prefix="/matching", tags=["matching"])


@router.post("/invoices/{invoice_id}/match", response_model=MatchResultRead)
def run_matching(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Run deterministic matching for an invoice."""
    invoice = (
        db.query(Invoice)
        .filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id)
        .first()
    )
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found",
        )

    match_result = match_invoice(db=db, invoice=invoice, actor_id=current_user.id)
    return match_result


@router.get("/invoices/{invoice_id}/match-result", response_model=MatchResultRead)
def get_match_result(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get match result for an invoice of this company."""
    match_result = (
        db.query(MatchResult)
        .join(Invoice, Invoice.id == MatchResult.invoice_id)
        .filter(MatchResult.invoice_id == invoice_id, Invoice.org_id == current_org_id)
        .first()
    )
    if not match_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match result not found",
        )
    return match_result


@router.get("/match-line-results/{match_result_id}", response_model=List[MatchLineResultRead])
def get_match_line_results(
    match_result_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get per-line match results."""
    # The match result must belong to an invoice of this company
    match_result = (
        db.query(MatchResult)
        .join(Invoice, Invoice.id == MatchResult.invoice_id)
        .filter(MatchResult.id == match_result_id, Invoice.org_id == current_org_id)
        .first()
    )
    if not match_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match result not found",
        )

    line_results = (
        db.query(MatchLineResult)
        .filter(MatchLineResult.match_result_id == match_result_id)
        .all()
    )
    return line_results


@router.post("/invoices/{invoice_id}/duplicates", response_model=dict)
def check_duplicates(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Check invoice for duplicates."""
    invoice = (
        db.query(Invoice)
        .filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id)
        .first()
    )
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found",
        )

    return check_duplicate_invoice(db=db, invoice=invoice, actor_id=current_user.id)


@router.post("/invoices/{invoice_id}/exceptions", response_model=List[dict])
def generate_exceptions(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Generate exception records from match results."""
    match_result = (
        db.query(MatchResult)
        .filter(MatchResult.invoice_id == invoice_id)
        .first()
    )
    if not match_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match result not found. Run matching first.",
        )

    invoice = (
        db.query(Invoice)
        .filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id)
        .first()
    )
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found",
        )

    exceptions = generate_exceptions_from_match(
        db=db, invoice=invoice, match_result=match_result, actor_id=current_user.id
    )

    return [
        {
            "id": str(exc.id),
            "type": exc.type,
            "status": exc.status,
            "amount_at_risk": money_str(exc.amount_at_risk or 0),
            "reason": exc.reason,
            "recommended_resolution": exc.recommended_resolution,
            "assigned_role": exc.assigned_role,
            "created_at": exc.created_at.isoformat() if exc.created_at else None,
        }
        for exc in exceptions
    ]


@router.get("/tolerance-policies", response_model=List[TolerancePolicyRead])
def list_tolerance_policies(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List tolerance policies for the organization."""
    return (
        db.query(TolerancePolicy)
        .filter(TolerancePolicy.org_id == current_org_id)
        .order_by(TolerancePolicy.created_at.desc())
        .all()
    )


@router.post("/tolerance-policies", response_model=TolerancePolicyRead)
def create_tolerance_policy(
    policy_in: TolerancePolicyCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a tolerance policy for the organization."""
    from app.models.payment import TolerancePolicy
    from datetime import datetime

    policy = TolerancePolicy(
        org_id=current_org_id,
        pct=policy_in.pct,
        abs_amount=policy_in.abs_amount,
    )
    db.add(policy)
    db.commit()
    db.refresh(policy)
    return policy
