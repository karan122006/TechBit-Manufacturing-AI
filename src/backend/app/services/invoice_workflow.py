"""Invoice workflow steps that used to live in the HTTP handlers: process (controls + matching)
and human approval. Handlers now parse, authorise, call one of these and shape the response.

Rules kept here (unchanged from the handlers):
  - Processing NEVER approves: a clean invoice goes to awaiting_approval for a person.
  - Approval is human-only, within the role's limit, and refused while any exception is open,
    any field awaits review, the supplier is unverified or the invoice is a duplicate.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.exceptions import ExceptionRecord
from app.models.invoice import Invoice, InvoiceField
from app.services.invoice_status import INV_APPROVED, INV_AWAITING_APPROVAL, set_invoice_status


class WorkflowError(Exception):
    """A workflow rule refused the step. ``status_code`` is the HTTP status the API returns."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _money_str(v: Any) -> Optional[str]:
    from app.services.money_format import money_str
    return money_str(v)


def process_invoice(db: Session, inv: Invoice, actor_id: Optional[UUID]) -> dict[str, Any]:
    """Controls first, then 3-way matching; commits. Returns the /process response payload."""
    from app.services.documents import apply_record_control_checks, sync_control_status_before_match
    from app.services.exception_helpers import get_unresolved_exceptions
    from app.services.matching import generate_exceptions_from_match, match_invoice

    if inv.status in ("paid", "rejected"):
        raise WorkflowError(400, f"Cannot process invoice in status '{inv.status}'")

    # Stage 2 controls: verify duplicate, supplier/PO/missing_po consistency before any matching
    apply_record_control_checks(db, inv, actor_id=actor_id)
    pre_blocked = sync_control_status_before_match(db, inv)
    if pre_blocked is not None:
        open_exs = get_unresolved_exceptions(db, inv.id)
        payload = {
            "invoice_id": str(inv.id), "status": pre_blocked, "match": None,
            "duplicate": pre_blocked == "exception" and any(e.type == "duplicate_invoice" for e in open_exs),
            "exceptions_created": len(open_exs),
        }
        if pre_blocked == "extraction_review":
            payload["message"] = "Low-confidence fields must be reviewed first"
        return payload

    match_result = match_invoice(db=db, invoice=inv, actor_id=actor_id)
    exceptions_created = []
    if match_result.verdict != "clean" or (match_result.amount_at_risk and Decimal(str(match_result.amount_at_risk)) > Decimal("0")):
        exceptions_created = generate_exceptions_from_match(db=db, invoice=inv, match_result=match_result, actor_id=actor_id)
    post_blocked = sync_control_status_before_match(db, inv)
    set_invoice_status(inv, post_blocked or INV_AWAITING_APPROVAL)
    db.commit()
    return {
        "invoice_id": str(inv.id),
        "status": inv.status,
        "match": {
            "verdict": match_result.verdict,
            "expected_total": _money_str(match_result.expected_total),
            "amount_at_risk": _money_str(match_result.amount_at_risk),
            "lines_verified": match_result.lines_verified,
            "lines_total": match_result.lines_total,
        },
        "exceptions_created": len(exceptions_created),
    }


def approve_invoice(db: Session, inv: Invoice, actor_id: UUID, role: str) -> None:
    """Human approval with role, limit and control checks; commits. Raises WorkflowError when refused."""
    from app.services.audit import create_audit_entry
    from app.services.documents import apply_record_control_checks
    from app.services.exceptions import APPROVAL_LIMITS, TERMINAL_EXCEPTION_STATUSES
    from app.services.row_locks import lock_invoice

    if role not in ("manager", "controller", "admin"):
        raise WorkflowError(403, f"Role '{role}' cannot approve invoices")

    # Lock, then decide on fresh state: an exception raised or a field reopened by a concurrent
    # request must be seen by the checks below.
    lock_invoice(db, inv.id)
    db.refresh(inv)

    if inv.status not in ("awaiting_approval", "exception", "approved"):
        raise WorkflowError(400, f"Cannot approve invoice in status '{inv.status}'")

    total = Decimal(str(inv.total or 0))
    limit = APPROVAL_LIMITS.get(role, Decimal("0"))
    if total > limit:
        raise WorkflowError(403, f"Invoice total {total} exceeds {role} limit {limit}")

    # Re-verify supplier/PO/duplicate controls on the stored record before approval (no new missing_* minted)
    apply_record_control_checks(db, inv, actor_id=actor_id, include_missing=False)
    if inv.duplicate_of is not None:
        raise WorkflowError(400, "Cannot approve invoice linked as duplicate_of another invoice")
    if inv.supplier_id is None:
        raise WorkflowError(
            400,
            "Cannot approve invoice without a verified linked supplier (supplier_id is None). Link a known supplier and resolve supplier exceptions first.",
        )

    # Stage 2 Task 1: NEVER resolve exceptions via invoice approve. Every non-terminal exception
    # must be resolved individually through /exceptions/{id}/actions with role, limit & SoD checks.
    unresolved_excs = db.query(ExceptionRecord).filter(
        ExceptionRecord.invoice_id == inv.id,
        ExceptionRecord.status.notin_(TERMINAL_EXCEPTION_STATUSES),
    ).all()
    if unresolved_excs:
        types = sorted({e.type for e in unresolved_excs})
        raise WorkflowError(
            400,
            f"Cannot approve invoice with {len(unresolved_excs)} unresolved exception(s) ({', '.join(types)}). "
            "Resolve each exception via /exceptions/{id}/actions first.",
        )

    # Never approve unreviewed extraction
    if inv.status == "extraction_review":
        raise WorkflowError(400, "Cannot approve invoice in extraction_review status")

    latest_vstatus: dict[str, str] = {}
    for pf in sorted(db.query(InvoiceField).filter(InvoiceField.invoice_id == inv.id).all(), key=lambda x: (x.field, x.version)):
        latest_vstatus[pf.field] = pf.validation_status
    if any(v == "pending_review" for v in latest_vstatus.values()):
        raise WorkflowError(400, "Cannot approve invoice with fields pending review")

    if inv.status in ("paid", "rejected") or inv.status not in ("awaiting_approval", "exception", INV_APPROVED):
        raise WorkflowError(400, f"Cannot approve invoice in status '{inv.status}'")

    before_status = inv.status
    set_invoice_status(inv, INV_APPROVED)
    inv.human_touches = (inv.human_touches or 0) + 1
    create_audit_entry(
        db=db, org_id=inv.org_id, actor_type="user", actor_id=str(actor_id),
        action="invoice.approved", entity_type="invoice", entity_id=str(inv.id),
        before={"status": before_status}, after={"status": inv.status},
        reason=f"Human approved invoice by role {role}",
    )
    db.commit()
