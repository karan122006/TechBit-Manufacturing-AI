"""Exception management and approval workflow service (Phase 4).

Deterministic approval logic with role limits and segregation of duties.
AI never approves payments or releases holds.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.exceptions import Approval, ExceptionAction, ExceptionRecord
from app.models.invoice import Invoice
from app.services.audit import create_audit_entry, get_last_audit_hash

# Approval limits by role (in MYR)
APPROVAL_LIMITS = {
    "viewer": Decimal("0"),
    "clerk": Decimal("0"),  # Clerk cannot approve financial exceptions
    "manager": Decimal("5000.00"),  # Manager can approve up to RM5,000
    "controller": Decimal("999999999.00"),  # Controller unlimited
    "admin": Decimal("999999999.00"),  # Admin unlimited
}

# Exception actions
ACTION_APPROVE = "approve"
ACTION_REJECT = "reject"
ACTION_REQUEST_CLARIFICATION = "request_clarification"
ACTION_HOLD_PAYMENT = "hold_payment"
ACTION_ACCEPT_PARTIAL = "accept_partial"
ACTION_ESCALATE = "escalate"
ACTION_REASSIGN = "reassign"
ACTION_NOT_DUPLICATE = "not_duplicate"

TERMINAL_EXCEPTION_STATUSES = ("resolved", "rejected")

# Possible fraud or paying twice: serious whatever priority a person gave it
SERIOUS_TYPES = ("bank_detail_change", "unknown_supplier", "supplier_mismatch", "duplicate_invoice")


def is_serious(e: ExceptionRecord) -> bool:
    """Still open and needing action first."""
    return e.status not in TERMINAL_EXCEPTION_STATUSES and (e.priority == "high" or e.type in SERIOUS_TYPES)

# Invoice statuses live in invoice_status (single owner); re-exported here for existing imports.
from app.services.invoice_status import (  # noqa: E402,F401
    INV_APPROVED, INV_AWAITING_APPROVAL, INV_EXCEPTION, INV_EXTRACTION_REVIEW, INV_MATCHING,
    INV_OVERDUE, INV_PAID, INV_PARTIALLY_PAID, INV_PROCESSING, INV_RECEIVED, INV_REJECTED,
    INV_SCHEDULED_FOR_PAYMENT, set_invoice_status,
)


def _supplier_field_editor_ids(db: Session, exception: ExceptionRecord) -> set[str]:
    """Collect user IDs (normalised lowercase strings) of users who edited supplier_name on this invoice."""
    from sqlalchemy import or_
    from app.models.audit import AuditLog
    from app.models.invoice import InvoiceField

    editor_ids: set[str] = set()
    rows = (
        db.query(InvoiceField.set_by)
        .filter(
            InvoiceField.invoice_id == exception.invoice_id,
            InvoiceField.field == "supplier_name",
            InvoiceField.set_by.is_not(None),
        )
        .all()
    )
    for (sid,) in rows:
        if sid is not None:
            editor_ids.add(str(sid).lower())

    audit_rows = (
        db.query(AuditLog.actor_id)
        .filter(
            AuditLog.action == "invoice.field_corrected",
            AuditLog.entity_id == str(exception.invoice_id),
            or_(AuditLog.reason.like("%supplier_name%"), AuditLog.after.like("%supplier_name%")),
            AuditLog.actor_id.is_not(None),
        )
        .all()
    )
    for (aid,) in audit_rows:
        if aid:
            editor_ids.add(str(aid).lower())

    return editor_ids


def check_approval_permission(
    db: Session,
    exception: ExceptionRecord,
    actor_id: UUID,
    actor_role: str,
    action: str,
    amount: Optional[Decimal] = None,
) -> tuple[bool, str]:
    """Check if user has permission to perform an action on an exception."""
    # Viewers cannot perform actions
    if actor_role == "viewer":
        return False, "Viewers cannot perform exception actions"

    # Item 3: unknown_supplier / supplier_mismatch resolvable only by controller/admin,
    # and NEVER by the person who edited the supplier field (applies to every role incl. controller/admin).
    if exception.type in ("unknown_supplier", "supplier_mismatch"):
        non_closing_actions = (ACTION_ESCALATE, ACTION_REASSIGN)
        if action not in non_closing_actions:
            if actor_role not in ("controller", "admin"):
                return False, f"{exception.type} exceptions can only be resolved by a controller or admin"
            editor_ids = _supplier_field_editor_ids(db, exception)
            if actor_id is not None and str(actor_id).lower() in editor_ids:
                return False, "Segregation of duties: person who edited the supplier field cannot resolve supplier exceptions on this invoice"

    # Segregation of duties: user cannot approve an exception they created/assigned
    if action in (ACTION_APPROVE, ACTION_ACCEPT_PARTIAL):
        if exception.assigned_to == actor_id and actor_role not in ("controller", "admin"):
            return False, "Segregation of duties: cannot approve an exception assigned to yourself"

        limit = APPROVAL_LIMITS.get(actor_role, Decimal("0"))
        if amount is not None and amount > limit:
            return False, f"Amount {amount} exceeds {actor_role} approval limit {limit}"

        # Manager limit applies to FULL invoice total, never only exception/pay amount
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv and inv.total is not None:
            inv_total = Decimal(str(inv.total))
            if actor_role == "manager" and inv_total > limit:
                return False, f"Invoice total {inv_total} exceeds manager limit {limit}"

    # Controller/admin can do anything
    if actor_role in ("controller", "admin"):
        return True, "Authorized"

    # Clerk can only request clarification or escalate, not approve/reject
    if actor_role == "clerk":
        if action in (ACTION_APPROVE, ACTION_REJECT, ACTION_ACCEPT_PARTIAL):
            return False, "Clerk role cannot approve or reject financial exceptions"
        return True, "Authorized"

    # Manager
    if actor_role == "manager":
        return True, "Authorized"

    return False, "Unknown role"


def _status_after_resolution(db: Session, inv: Invoice, exception: ExceptionRecord, hold_amount: Any) -> str:
    """Invoice status once ``exception`` is resolved by a person (approve / accept partial).

    Never approves while another exception is open, a field is still pending review, the supplier
    is unknown or the invoice is a suspected duplicate.
    """
    from app.models.invoice import InvoiceField

    if inv.status == INV_REJECTED:
        return INV_REJECTED
    other_open = (
        db.query(ExceptionRecord)
        .filter(
            ExceptionRecord.invoice_id == inv.id,
            ExceptionRecord.id != exception.id,
            ExceptionRecord.status.notin_(TERMINAL_EXCEPTION_STATUSES),
        )
        .count()
    )
    pending_fields = (
        db.query(InvoiceField)
        .filter(InvoiceField.invoice_id == inv.id, InvoiceField.validation_status == "pending_review")
        .count()
    )
    strict_types = {"unknown_supplier", "supplier_mismatch", "bank_detail_change", "contract_deviation", "extraction_uncertainty"}
    if inv.supplier_id is None:
        return INV_EXCEPTION
    if other_open > 0 or pending_fields > 0 or inv.duplicate_of is not None:
        return INV_EXCEPTION if other_open > 0 else (INV_EXTRACTION_REVIEW if pending_fields > 0 else INV_AWAITING_APPROVAL)
    if exception.type in strict_types or hold_amount is not None and Decimal(str(hold_amount)) > 0:
        return INV_AWAITING_APPROVAL
    return INV_APPROVED


def perform_exception_action(
    db: Session,
    exception: ExceptionRecord,
    actor_id: UUID,
    actor_role: str,
    action: str,
    comment: Optional[str] = None,
    pay_amount: Optional[Decimal] = None,
    hold_amount: Optional[Decimal] = None,
) -> ExceptionAction:
    """Perform one-click action on an exception with permission checks."""
    # Lock the invoice and re-read the exception, so two people acting at once (approve vs reject,
    # or a double click) cannot both pass the "still open" check below.
    from app.services.row_locks import lock_invoice
    lock_invoice(db, exception.invoice_id)
    db.refresh(exception)
    # Normalise duplicate-override aliases; on a duplicate_invoice exception, "approve" is treated as
    # an attempted 'not a duplicate' override (subject to controller/admin role + mandatory comment).
    if action in ("not_duplicate", "not_a_duplicate"):
        action = ACTION_NOT_DUPLICATE
    is_dup = exception.type == "duplicate_invoice"
    if is_dup and action == ACTION_APPROVE:
        action = ACTION_NOT_DUPLICATE

    valid_actions = [
        ACTION_APPROVE, ACTION_REJECT, ACTION_REQUEST_CLARIFICATION,
        ACTION_HOLD_PAYMENT, ACTION_ACCEPT_PARTIAL, ACTION_ESCALATE, ACTION_REASSIGN,
        ACTION_NOT_DUPLICATE,
    ]
    if action not in valid_actions:
        raise ValueError(f"Invalid action: {action}. Valid: {valid_actions}")

    # Duplicate-invoice specific restrictions (checked BEFORE permission so rules are explicit)
    if is_dup:
        if action == ACTION_NOT_DUPLICATE:
            if actor_role not in ("controller", "admin"):
                raise ValueError("Only a controller or admin can mark a duplicate_invoice exception as 'not a duplicate'")
            if not (comment and comment.strip()):
                raise ValueError("A non-empty comment is required when marking a duplicate_invoice exception as 'not a duplicate'")
        elif action not in (ACTION_REJECT, ACTION_ESCALATE, ACTION_REASSIGN):
            raise ValueError(
                f"duplicate_invoice exception cannot be resolved with action '{action}'. "
                "Reject the invoice (action='reject') or have controller/admin mark 'not_duplicate' with a comment."
            )

    # Check if exception already resolved
    if exception.status in ("resolved", "rejected") and action not in (ACTION_REQUEST_CLARIFICATION,):
        raise ValueError(f"Exception is already {exception.status}. Cannot perform '{action}'.")

    # Controller-only control types for resolution
    if exception.type == "bank_detail_change" and action in (ACTION_APPROVE, ACTION_ACCEPT_PARTIAL, ACTION_HOLD_PAYMENT, ACTION_NOT_DUPLICATE):
        if actor_role not in ("controller", "admin"):
            raise ValueError("bank_detail_change exceptions can only be resolved by a controller or admin")

    amount = Decimal(str(pay_amount or hold_amount)) if (pay_amount is not None or hold_amount is not None) else None
    allowed, message = check_approval_permission(db, exception, actor_id, actor_role, action, amount)
    if not allowed:
        raise ValueError(f"Permission denied: {message}")

    now = datetime.now(timezone.utc)
    # Capture before state
    before = {
        "status": exception.status,
        "assigned_to": str(exception.assigned_to) if exception.assigned_to else None,
        "assigned_role": exception.assigned_role,
    }

    # Apply action effects
    if action == ACTION_APPROVE:
        exception.status = "resolved"
        exception.resolved_at = now
        # Update invoice status to approved ONLY if no unresolved (non-terminal) exceptions remain
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            set_invoice_status(inv, _status_after_resolution(db, inv, exception, hold_amount))
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_NOT_DUPLICATE:
        # Controller/admin explicitly marked not a duplicate with comment — never auto-approves invoice
        exception.status = "resolved"
        exception.resolved_at = now
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            inv.duplicate_of = None
            other_open = (
                db.query(ExceptionRecord)
                .filter(
                    ExceptionRecord.invoice_id == inv.id,
                    ExceptionRecord.id != exception.id,
                    ExceptionRecord.status.notin_(TERMINAL_EXCEPTION_STATUSES),
                )
                .count()
            )
            if inv.status == INV_REJECTED:
                set_invoice_status(inv, INV_REJECTED)
            elif other_open > 0:
                set_invoice_status(inv, INV_EXCEPTION)
            else:
                set_invoice_status(inv, INV_AWAITING_APPROVAL)
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_REJECT:
        exception.status = "rejected"
        exception.resolved_at = now
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            set_invoice_status(inv, INV_REJECTED)
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_HOLD_PAYMENT:
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            set_invoice_status(inv, INV_EXCEPTION)
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_ACCEPT_PARTIAL:
        exception.status = "resolved"
        exception.resolved_at = now
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            # Partial acceptance approves paying pay_amount and holds the rest; the hold is enforced
            # by payments.payable_amount. Anything else still open keeps the invoice blocked.
            set_invoice_status(inv, _status_after_resolution(db, inv, exception, None))
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_REQUEST_CLARIFICATION:
        exception.status = "awaiting_vendor"
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            set_invoice_status(inv, INV_AWAITING_APPROVAL)
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_ESCALATE:
        exception.assigned_role = "controller"
        exception.status = "escalated"
        inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
        if inv:
            inv.human_touches = (inv.human_touches or 0) + 1

    elif action == ACTION_REASSIGN:
        exception.status = "open"
        exception.assigned_to = None
        exception.escalated_to_id = exception.escalated_to_name = exception.escalated_to_email = exception.priority = None

    exception.updated_at = now

    # Record action
    ea = ExceptionAction(
        exception_id=exception.id,
        action=action,
        actor_id=actor_id,
        actor_role=actor_role,
        decided_at=now,
        comment=comment,
        pay_amount=Decimal(str(pay_amount)) if pay_amount is not None else None,
        hold_amount=Decimal(str(hold_amount)) if hold_amount is not None else None,
    )
    db.add(ea)
    db.flush()

    # Record approval record for approvals/rejections
    if action in (ACTION_APPROVE, ACTION_REJECT, ACTION_ACCEPT_PARTIAL, ACTION_NOT_DUPLICATE):
        approval = Approval(
            org_id=exception.org_id,
            exception_id=exception.id,
            actor_id=actor_id,
            action=action,
            pay_amount=pay_amount,
            hold_amount=hold_amount,
            comment=comment,
            decided_at=now,
        )
        db.add(approval)
        db.flush()

    # Audit log
    after = {
        "status": exception.status,
        "assigned_to": str(exception.assigned_to) if exception.assigned_to else None,
        "assigned_role": exception.assigned_role,
        "action": action,
        "pay_amount": pay_amount,
        "hold_amount": hold_amount,
    }
    prev_hash = get_last_audit_hash(db, exception.org_id)
    create_audit_entry(
        db=db,
        org_id=exception.org_id,
        actor_type="user",
        actor_id=str(actor_id),
        action=f"exception.action:{action}",
        entity_type="exception",
        entity_id=str(exception.id),
        before=before,
        after=after,
        reason=comment or f"Exception action: {action}",
        prev_hash=prev_hash,
        hash_value="",
    )

    db.commit()
    db.refresh(ea)
    return ea


def get_exception(db: Session, exc_id: UUID, org_id: UUID) -> Optional[ExceptionRecord]:
    """Get exception by ID within an organization."""
    return (
        db.query(ExceptionRecord)
        .filter(ExceptionRecord.id == exc_id, ExceptionRecord.org_id == org_id)
        .first()
    )


def list_exceptions(
    db: Session,
    org_id: UUID,
    status: Optional[str] = None,
    exc_type: Optional[str] = None,
    invoice_id: Optional[UUID] = None,
) -> list[ExceptionRecord]:
    """List exceptions for an organization with optional filters."""
    query = db.query(ExceptionRecord).filter(ExceptionRecord.org_id == org_id)
    if status:
        query = query.filter(ExceptionRecord.status == status)
    if exc_type:
        query = query.filter(ExceptionRecord.type == exc_type)
    if invoice_id is not None:
        query = query.filter(ExceptionRecord.invoice_id == invoice_id)
    return query.order_by(ExceptionRecord.created_at.desc()).all()


def get_exception_history(db: Session, exc_id: UUID, org_id: UUID) -> list[ExceptionAction]:
    """Get resolution history (action history) for an exception."""
    return (
        db.query(ExceptionAction)
        .join(ExceptionRecord, ExceptionAction.exception_id == ExceptionRecord.id)
        .filter(ExceptionAction.exception_id == exc_id, ExceptionRecord.org_id == org_id)
        .order_by(ExceptionAction.decided_at)
        .all()
    )


def escalate_exception(
    db: Session,
    exception: ExceptionRecord,
    actor: Any,
    actor_role: str,
    *,
    kind: str,
    issue: str,
    fix: str,
    subject: Optional[str] = None,
    priority: Optional[str] = None,
    user_id: Optional[UUID] = None,
    name: Optional[str] = None,
    email: Optional[str] = None,
) -> dict[str, Any]:
    """Hand a problem to a teammate (kind "team") or someone outside ("supplier" / "other") and email them.

    Returns the email that was written and whether it was sent, so the caller can offer it to the
    person to send themselves when email is not set up.
    """
    from app.config import settings
    from app.models.org import Organization
    from app.models.user import User, UserMembership
    from app.services.account_tokens import invited_user_ids
    from app.services.mailer import mail_account, send_email

    if kind == "team":
        member = (
            db.query(User)
            .join(UserMembership, UserMembership.user_id == User.id)
            .filter(User.id == user_id, UserMembership.org_id == exception.org_id)
            .first()
        )
        # Someone invited but not signed in yet can still be asked by email; someone turned off cannot
        invited = member is not None and member.id in invited_user_ids(db, exception.org_id)
        if member is None or not (member.is_active or invited):
            raise ValueError("Choose a member of your team who has access")
        if priority is None:
            raise ValueError("Choose a priority: high, medium or low")
        user_id, name, email = member.id, member.full_name, member.email
    else:
        # Mail to any address goes out in the company's name, so it takes more than a clerk
        if actor_role not in ("manager", "controller", "admin"):
            raise ValueError("Only a manager, controller or admin can escalate to someone outside the company")
        user_id, name = None, (name or "").strip()
        if not name or not email:
            raise ValueError("Enter the name and email of the person outside")

    perform_exception_action(
        db, exception, actor.id, actor_role, ACTION_ESCALATE,
        comment=f"Escalated to {name} <{email}>{f', {priority} priority' if priority else ''}. Issue: {issue} To fix: {fix}",
    )
    exception.escalated_to_id, exception.escalated_to_name, exception.escalated_to_email = user_id, name, email
    exception.priority = priority
    db.commit()

    inv = db.query(Invoice).filter(Invoice.id == exception.invoice_id).first()
    org = db.query(Organization).filter(Organization.id == exception.org_id).first()
    number = inv.invoice_number if inv else ""
    subject = " ".join((subject or f"Invoice {number}: action needed").split())
    lines = [f"Hello {name},", f"{actor.full_name} at {org.name} needs your help with invoice {number}."]
    if priority:
        lines.append(f"Priority: {priority.capitalize()}")
    lines += [f"What the issue is:\n{issue}", f"What to fix:\n{fix}"]
    lines.append(f"Open it in Eunomic: {settings.public_app_url}" if kind == "team" else f"Please reply to {actor.email}.")
    if kind == "team" and invited:
        lines.append("Not signed in before? Choose your password with the link in your invitation first.")
    body = "\n\n".join(lines) + "\n"
    problem = send_email(email, subject, body, reply_to=actor.email, account=mail_account(db, exception.org_id))
    return {
        "status": exception.status, "to": email, "name": name, "subject": subject, "body": body,
        "emailed": problem is None, "email_problem": problem,
    }
