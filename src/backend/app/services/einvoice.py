"""The e-invoice behind a supplier invoice: is it valid on MyInvois, does it match, and the 72-hour window.

A Malaysian buyer can ask the supplier to cancel a wrong e-invoice only within 72 hours of MyInvois
validating it; after that it stands and must be corrected with a credit or debit note. So TechBit
checks the e-invoice as soon as an invoice carrying its UID arrives, compares what MyInvois holds
with what the invoice and the company's records say, and shows the time left to reject.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.supplier import Supplier
from app.services.audit import create_audit_entry, get_last_audit_hash
from app.services.myinvois import MyInvoisClient, MyInvoisError

REJECT_WINDOW = timedelta(hours=72)

ClientFactory = Callable[[str], MyInvoisClient]


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_dt(text: Any) -> Optional[datetime]:
    if not text:
        return None
    try:
        return _aware(datetime.fromisoformat(str(text).replace("Z", "+00:00")))
    except ValueError:
        return None


def _norm_id(text: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def window(inv: Invoice, now: Optional[datetime] = None) -> dict[str, Any]:
    """The rejection window from what is stored on the invoice."""
    now = now or datetime.now(timezone.utc)
    validated = _aware(inv.myinvois_validated_at)
    if validated is None:
        return {"validated_at": None, "reject_by": None, "hours_left": None, "open": None}
    reject_by = validated + REJECT_WINDOW
    left = (reject_by - now).total_seconds() / 3600
    return {"validated_at": validated.isoformat(), "reject_by": reject_by.isoformat(),
            "hours_left": round(max(left, 0.0), 1), "open": left > 0}


def summary(db: Session, inv: Invoice, now: Optional[datetime] = None) -> dict[str, Any]:
    """What TechBit knows about the invoice's e-invoice, without calling MyInvois."""
    org = db.query(Organization).filter(Organization.id == inv.org_id).first()
    connected = MyInvoisClient.configured() and bool(org and org.tax_id)
    if not inv.myinvois_uid:
        state = "no_uid"
    elif inv.myinvois_rejected_at:
        state = "rejection_requested"
    elif inv.myinvois_status and inv.myinvois_checked_at:
        state = inv.myinvois_status.lower()
    else:
        state = "not_checked"
    return {
        "uid": inv.myinvois_uid,
        "state": state,
        "connected": connected,
        "needs": None if connected else ("company TIN" if MyInvoisClient.configured() else "MyInvois connection"),
        "checked_at": _aware(inv.myinvois_checked_at).isoformat() if inv.myinvois_checked_at else None,
        "rejected_at": _aware(inv.myinvois_rejected_at).isoformat() if inv.myinvois_rejected_at else None,
        "reject_reason": inv.myinvois_reject_reason,
        **window(inv, now),
    }


def _client_for(db: Session, inv: Invoice, factory: Optional[ClientFactory]) -> MyInvoisClient:
    org = db.query(Organization).filter(Organization.id == inv.org_id).first()
    if not (org and org.tax_id):
        raise MyInvoisError(400, "NoCompanyTin", "Add your company's TIN in company settings to use MyInvois")
    if factory is None:
        if not MyInvoisClient.configured():
            raise MyInvoisError(400, "NotConnected", "MyInvois is not connected on this TechBit server")
        return MyInvoisClient(org.tax_id)
    return factory(org.tax_id)


def check(db: Session, inv: Invoice, factory: Optional[ClientFactory] = None) -> dict[str, Any]:
    """Fetch the e-invoice from MyInvois, store its status and validation time, and compare it."""
    if not inv.myinvois_uid:
        raise MyInvoisError(400, "NoUid", "This invoice has no e-invoice UID")
    client = _client_for(db, inv, factory)
    doc = client.get_document(inv.myinvois_uid.strip())
    org = db.query(Organization).filter(Organization.id == inv.org_id).first()
    sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None

    inv.myinvois_status = str(doc.get("status") or "")[:30] or None
    inv.myinvois_validated_at = _parse_dt(doc.get("dateTimeValidated")) or inv.myinvois_validated_at
    inv.myinvois_checked_at = datetime.now(timezone.utc)
    if doc.get("rejectRequestDateTime") and not inv.myinvois_rejected_at:
        inv.myinvois_rejected_at = _parse_dt(doc.get("rejectRequestDateTime"))

    checks = []

    def add(key: str, label: str, ours: Any, theirs: Any, ok: Optional[bool]) -> None:
        checks.append({"key": key, "label": label, "ours": None if ours in (None, "") else str(ours),
                       "myinvois": None if theirs in (None, "") else str(theirs), "ok": ok})

    status = (doc.get("status") or "").lower()
    add("status", "Valid on MyInvois", None, doc.get("status"), status == "valid")
    their_total = doc.get("totalPayableAmount")
    try:
        same_total = abs(Decimal(str(their_total)) - Decimal(str(inv.total))) <= Decimal("0.01") if their_total is not None and inv.total is not None else None
    except (InvalidOperation, TypeError):
        same_total = None
    add("total", "Amount payable", inv.total, their_total, same_total)
    add("number", "Invoice number", inv.invoice_number, doc.get("internalId"),
        _norm_id(inv.invoice_number) == _norm_id(doc.get("internalId")) if doc.get("internalId") else None)
    sup_tin = sup.tax_id if sup else None
    add("supplier_tin", "Supplier TIN", sup_tin, doc.get("issuerTin"),
        _norm_id(sup_tin) == _norm_id(doc.get("issuerTin")) if sup_tin and doc.get("issuerTin") else None)
    add("buyer_tin", "Issued to your company", org.tax_id if org else None, doc.get("receiverId"),
        _norm_id(org.tax_id) == _norm_id(doc.get("receiverId")) if org and org.tax_id and doc.get("receiverId") else None)

    db.add(inv)
    db.commit()
    problems = [c for c in checks if c["ok"] is False]
    return {**summary(db, inv), "checks": checks, "problems": len(problems),
            "issuer_name": doc.get("issuerName"), "long_id": doc.get("longId")}


def reject(db: Session, inv: Invoice, actor_id: Any, reason: str, factory: Optional[ClientFactory] = None,
           now: Optional[datetime] = None) -> dict[str, Any]:
    """Ask the supplier, through MyInvois, to cancel the e-invoice. Once only, within 72 hours."""
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise MyInvoisError(400, "ReasonRequired", "Say why the e-invoice is wrong (the supplier sees this)")
    if not inv.myinvois_uid:
        raise MyInvoisError(400, "NoUid", "This invoice has no e-invoice UID")
    if inv.myinvois_rejected_at:
        raise MyInvoisError(400, "AlreadyRejected", "Rejection was already requested for this e-invoice")
    w = window(inv, now)
    if w["open"] is False:
        raise MyInvoisError(400, "OperationPeriodOver",
                            "The 72-hour window has passed; ask the supplier for a credit note instead")
    client = _client_for(db, inv, factory)
    client.reject_document(inv.myinvois_uid.strip(), reason[:300])
    inv.myinvois_rejected_at = now or datetime.now(timezone.utc)
    inv.myinvois_reject_reason = reason[:300]
    create_audit_entry(
        db=db, org_id=inv.org_id, actor_type="user", actor_id=str(actor_id), action="einvoice.rejection_requested",
        entity_type="invoice", entity_id=str(inv.id), before={"myinvois_status": inv.myinvois_status},
        after={"myinvois_uid": inv.myinvois_uid, "reason": reason[:300]},
        reason="Buyer requested rejection on MyInvois", prev_hash=get_last_audit_hash(db, inv.org_id), hash_value="",
    )
    db.add(inv)
    db.commit()
    return summary(db, inv, now)
