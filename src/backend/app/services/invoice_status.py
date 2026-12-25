"""Invoice workflow statuses and the one function that changes them.

Status used to be assigned in six modules (services, API handlers, the Malaysian tax module),
mostly with raw strings. Every change now goes through ``set_invoice_status``, which only
accepts the statuses below, so a typo or an undefined name can't silently create a new state.
"""
from __future__ import annotations

INV_RECEIVED = "received"
INV_PROCESSING = "processing"
INV_EXTRACTION_REVIEW = "extraction_review"
INV_MATCHING = "matching"
INV_EXCEPTION = "exception"
INV_AWAITING_APPROVAL = "awaiting_approval"
INV_APPROVED = "approved"
INV_SCHEDULED_FOR_PAYMENT = "scheduled_for_payment"
INV_PARTIALLY_PAID = "partially_paid"
INV_PAID = "paid"
INV_REJECTED = "rejected"
INV_OVERDUE = "overdue"

INVOICE_STATUSES = frozenset({
    INV_RECEIVED, INV_PROCESSING, INV_EXTRACTION_REVIEW, INV_MATCHING, INV_EXCEPTION,
    INV_AWAITING_APPROVAL, INV_APPROVED, INV_SCHEDULED_FOR_PAYMENT, INV_PARTIALLY_PAID,
    INV_PAID, INV_REJECTED, INV_OVERDUE,
})


def set_invoice_status(invoice, status: str) -> None:
    """Change an invoice's workflow status. Raises ValueError for an unknown status."""
    if status not in INVOICE_STATUSES:
        raise ValueError(f"Unknown invoice status: {status!r}")
    invoice.status = status
