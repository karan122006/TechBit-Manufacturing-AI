"""Serialize decisions that read rows and then write based on what they read.

Several flows check something and then act on it: "remaining balance covers this payment",
"this exception is still open", "the next field version is N", "no invoice with this number
exists", "the last audit hash is H". Two requests running at once (the API serves requests on
parallel threads; a double click or a client retry is enough) can both pass the check and
both write, overpaying an invoice, forking the audit chain or creating two versions with one number.

Each such flow first takes a write lock on the row that owns the decision, then reads, then
writes, then commits. The lock is a self-assigning UPDATE, which works on every engine we use:
PostgreSQL takes a row lock that other writers of that row wait for until commit; SQLite takes the
database write lock (other writers wait up to the busy timeout). Reads made after the lock see
everything committed before it.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.invoice import Invoice
from app.models.org import Organization


def lock_invoice(db: Session, invoice_id: UUID) -> None:
    """Hold the invoice row until the transaction ends. Call before reading what you will decide on."""
    db.execute(update(Invoice).where(Invoice.id == invoice_id).values(status=Invoice.status))


def lock_org(db: Session, org_id: UUID) -> None:
    """Hold the organization row: serializes org-wide decisions (audit chain, duplicate invoices)."""
    db.execute(update(Organization).where(Organization.id == org_id).values(slug=Organization.slug))
