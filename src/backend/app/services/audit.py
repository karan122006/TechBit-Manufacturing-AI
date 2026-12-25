"""Audit logging service for financial change tracking."""
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.user import User


def create_audit_entry(
    db: Session,
    org_id: UUID,
    actor_type: str,
    action: str,
    entity_type: str,
    entity_id: str,
    actor_id: Optional[UUID] = None,
    before: Optional[str] = None,
    after: Optional[str] = None,
    reason: Optional[str] = None,
    prev_hash: Optional[str] = None,
    hash_value: Optional[str] = None,
) -> AuditLog:
    """Create an audit log entry for a financial change."""
    import hashlib
    import json

    # The chain link is read under the org lock, so two entries written at once cannot share a
    # prev_hash (which would fork the tamper-evident chain). A prev_hash passed by the caller is
    # replaced by the authoritative one.
    from app.services.row_locks import lock_org
    lock_org(db, org_id)
    prev_hash = get_last_audit_hash(db, org_id)

    actor_str = str(actor_id) if actor_id else "system"
    at = datetime.now(timezone.utc)

    # Serialize before/after to JSON strings for SQLite Text column
    before_str = json.dumps(before, sort_keys=True, default=str) if isinstance(before, dict) else (str(before) if before is not None and not isinstance(before, str) else before)
    after_str = json.dumps(after, sort_keys=True, default=str) if isinstance(after, dict) else (str(after) if after is not None and not isinstance(after, str) else after)

    # Build the row content for hashing
    row_data = {
        "org_id": str(org_id),
        "at": at.isoformat(),
        "actor_type": actor_type,
        "actor_id": actor_str,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "before": before_str,
        "after": after_str,
        "reason": reason,
        "prev_hash": prev_hash or "",
    }
    row_string = json.dumps(row_data, sort_keys=True, default=str)
    computed_hash = hashlib.sha256(row_string.encode("utf-8")).hexdigest()

    entry = AuditLog(
        org_id=org_id,
        at=at,
        actor_type=actor_type,
        actor_id=actor_str,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before_str,
        after=after_str,
        reason=reason,
        prev_hash=prev_hash,
        hash=computed_hash,
    )
    db.add(entry)
    db.flush()
    return entry


def get_last_audit_hash(db: Session, org_id: UUID) -> Optional[str]:
    """Get the hash of the most recent audit entry for an organization."""
    entry = (
        db.query(AuditLog)
        .filter(AuditLog.org_id == org_id)
        .order_by(AuditLog.id.desc())
        .first()
    )
    return entry.hash if entry else None
