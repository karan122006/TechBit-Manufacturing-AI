"""Stage 3 APIs: org-defined custom fields (admin only) + captured entity search and export."""
from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_current_user_org, get_db
from app.models.extraction import CustomFieldDefinition, ExtractedEntity
from app.models.invoice import Invoice, InvoiceLine
from app.models.user import UserMembership
from app.services.audit import create_audit_entry, get_last_audit_hash

router = APIRouter(tags=["entities"])
custom_fields_router = APIRouter(prefix="/custom-fields", tags=["custom-fields"])
entities_router = APIRouter(prefix="/entities", tags=["entities"])
invoice_entities_router = APIRouter(prefix="/invoices", tags=["entities"])

_ALLOWED_FIELD_TYPES = {"text", "number", "money", "date", "email", "regex"}


def _actor_role(db: Session, user: Any, org_id: UUID) -> str:
    m = db.query(UserMembership).filter(UserMembership.user_id == user.id, UserMembership.org_id == org_id).first()
    return m.role if m else getattr(user, "role", None)


def _cf_to_dict(c: CustomFieldDefinition) -> dict:
    try:
        syns = json.loads(c.synonyms or "[]")
    except Exception:
        syns = []
    return {
        "id": str(c.id), "org_id": str(c.org_id), "name": c.name, "synonyms": syns,
        "field_type": c.field_type, "regex_pattern": c.regex_pattern,
        "is_active": c.is_active, "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@custom_fields_router.get("", response_model=list[dict])
def list_custom_fields(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    q = db.query(CustomFieldDefinition).filter(CustomFieldDefinition.org_id == current_org_id)
    if not include_inactive:
        q = q.filter(CustomFieldDefinition.is_active == True)
    return [_cf_to_dict(r) for r in q.order_by(CustomFieldDefinition.name).all()]


@custom_fields_router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
def create_or_update_custom_field(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    role = _actor_role(db, current_user, current_org_id)
    if role != "admin":
        raise HTTPException(status_code=403, detail=f"Only admin can define custom fields (your role: {role})")

    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 100:
        raise HTTPException(status_code=400, detail="Field 'name' is required (1..100 chars)")
    ftype = str(payload.get("field_type") or payload.get("type") or "text").strip().lower()
    if ftype not in _ALLOWED_FIELD_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported field_type '{ftype}'. Allowed: {sorted(_ALLOWED_FIELD_TYPES)}")
    syns = payload.get("synonyms") or []
    if isinstance(syns, str):
        syns = [s.strip() for s in re.split(r"[,;\n]", syns) if s.strip()]
    syns = [str(s).strip() for s in syns if str(s).strip()][:50]
    regex_pat = payload.get("regex_pattern")
    if regex_pat:
        try:
            re.compile(str(regex_pat))
        except re.error as e:
            raise HTTPException(status_code=400, detail=f"Invalid regex_pattern: {e}")
        regex_pat = str(regex_pat)[:500]

    existing = db.query(CustomFieldDefinition).filter(
        CustomFieldDefinition.org_id == current_org_id, CustomFieldDefinition.name == name,
    ).first()
    action = "custom_field.created"
    if existing:
        existing.synonyms = json.dumps(syns, ensure_ascii=False)
        existing.field_type = ftype
        existing.regex_pattern = regex_pat
        existing.is_active = True
        c = existing
        action = "custom_field.updated"
    else:
        c = CustomFieldDefinition(
            org_id=current_org_id, name=name, synonyms=json.dumps(syns, ensure_ascii=False),
            field_type=ftype, regex_pattern=regex_pat, is_active=True, created_by=current_user.id,
        )
        db.add(c)
    db.flush()

    prev_hash = get_last_audit_hash(db, current_org_id)
    create_audit_entry(
        db=db, org_id=current_org_id, actor_type="user", actor_id=str(current_user.id),
        action=action, entity_type="custom_field_definition", entity_id=str(c.id),
        before=None, after=_cf_to_dict(c), reason=f"Admin defined custom extraction field '{name}'",
        prev_hash=prev_hash, hash_value="",
    )
    db.commit()
    db.refresh(c)
    return _cf_to_dict(c)


@custom_fields_router.delete("/{field_id}", response_model=dict)
def deactivate_custom_field(
    field_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    role = _actor_role(db, current_user, current_org_id)
    if role != "admin":
        raise HTTPException(status_code=403, detail="Only admin can remove custom fields")
    c = db.query(CustomFieldDefinition).filter(
        CustomFieldDefinition.id == field_id, CustomFieldDefinition.org_id == current_org_id,
    ).first()
    if not c:
        raise HTTPException(status_code=404, detail="Custom field not found")
    c.is_active = False
    db.flush()
    prev_hash = get_last_audit_hash(db, current_org_id)
    create_audit_entry(
        db=db, org_id=current_org_id, actor_type="user", actor_id=str(current_user.id),
        action="custom_field.deactivated", entity_type="custom_field_definition", entity_id=str(c.id),
        before={"is_active": True}, after={"is_active": False}, reason=f"Admin deactivated custom field '{c.name}'",
        prev_hash=prev_hash, hash_value="",
    )
    db.commit()
    return _cf_to_dict(c)


def _entity_to_dict(e: ExtractedEntity, invoice_number: Optional[str] = None) -> dict:
    return {
        "id": str(e.id), "invoice_id": str(e.invoice_id) if e.invoice_id else None,
        "invoice_number": invoice_number, "label": e.label, "value": e.value,
        "normalized_value": e.normalized_value, "entity_type": e.entity_type, "type": e.entity_type,
        "page": e.page, "bbox": e.bbox,
        "confidence": float(e.confidence) if e.confidence is not None else None,
        "source_engine": e.source_engine,
    }


@invoice_entities_router.get("/{invoice_id}/entities", response_model=dict)
def list_invoice_entities(
    invoice_id: UUID,
    q: Optional[str] = None,
    entity_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    qry = db.query(ExtractedEntity).filter(ExtractedEntity.invoice_id == invoice_id)
    if entity_type:
        qry = qry.filter(ExtractedEntity.entity_type == entity_type)
    if q and q.strip():
        like = f"%{q.strip()}%"
        qry = qry.filter(or_(
            ExtractedEntity.label.ilike(like),
            ExtractedEntity.value.ilike(like),
            ExtractedEntity.normalized_value.ilike(like),
        ))
    rows = qry.order_by(ExtractedEntity.entity_type, ExtractedEntity.page, ExtractedEntity.label).all()
    ents = [_entity_to_dict(r, inv.invoice_number) for r in rows]
    cfs = [_cf_to_dict(c) for c in db.query(CustomFieldDefinition).filter(
        CustomFieldDefinition.org_id == current_org_id, CustomFieldDefinition.is_active == True,
    ).all()]
    return {
        "invoice_id": str(invoice_id), "invoice_number": inv.invoice_number,
        "tax_country": getattr(inv, "tax_country", None),
        "jurisdiction_confidence": str(inv.jurisdiction_confidence) if getattr(inv, "jurisdiction_confidence", None) is not None else None,
        "count": len(ents), "entities": ents,
        "custom_fields_entities": [e for e in ents if e["entity_type"].startswith("custom:")],
        "custom_field_definitions": cfs,
    }


@entities_router.get("/search", response_model=dict)
def search_entities(
    q: Optional[str] = None,
    entity_type: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    qry = db.query(ExtractedEntity, Invoice.invoice_number).join(
        Invoice, Invoice.id == ExtractedEntity.invoice_id
    ).filter(ExtractedEntity.org_id == current_org_id)
    if entity_type:
        qry = qry.filter(ExtractedEntity.entity_type == entity_type)
    if q and q.strip():
        like = f"%{q.strip()}%"
        qry = qry.filter(or_(
            ExtractedEntity.label.ilike(like),
            ExtractedEntity.value.ilike(like),
            ExtractedEntity.normalized_value.ilike(like),
        ))
    rows = qry.order_by(ExtractedEntity.created_at.desc()).limit(limit).all()
    return {"count": len(rows), "results": [_entity_to_dict(e, num) for e, num in rows]}


@invoice_entities_router.get("/{invoice_id}/export")
def export_invoice_capture(
    invoice_id: UUID,
    format: str = Query(default="csv"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    ent_rows = db.query(ExtractedEntity).filter(ExtractedEntity.invoice_id == inv.id).order_by(ExtractedEntity.entity_type, ExtractedEntity.id).all()
    lines = db.query(InvoiceLine).filter(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.line_no).all()

    if format.lower() == "json":
        return {
            "invoice_number": inv.invoice_number, "status": inv.status, "currency": inv.currency,
            "tax_country": inv.tax_country, "jurisdiction_confidence": str(inv.jurisdiction_confidence) if inv.jurisdiction_confidence is not None else None,
            "subtotal": str(inv.subtotal) if inv.subtotal is not None else None,
            "tax": str(inv.tax), "total": str(inv.total) if inv.total is not None else None,
            "lines": [
                {"line_no": l.line_no, "description": l.description, "sku": l.sku, "qty": str(l.qty), "uom": l.uom,
                 "unit_price": str(l.unit_price), "amount": str(l.amount),
                 "hs_code": l.hs_code, "discount_pct": str(l.discount_pct) if l.discount_pct is not None else None,
                 "tax_rate": str(l.tax_rate) if l.tax_rate is not None else None, "batch": l.batch}
                for l in lines
            ],
            "entities": [_entity_to_dict(e, inv.invoice_number) for e in ent_rows],
        }

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "label", "value", "normalized_value", "type", "page", "confidence", "source_engine"])
    for lbl, val in (("invoice_number", inv.invoice_number), ("subtotal", inv.subtotal), ("tax", inv.tax), ("total", inv.total), ("currency", inv.currency), ("tax_country", inv.tax_country), ("tax_rate", inv.tax_rate)):
        w.writerow(["header", lbl, "" if val is None else str(val), "" if val is None else str(val), f"core_{lbl}", 1, "1.0", "record"])
    for l in lines:
        w.writerow(["line", f"Line {l.line_no} description", l.description, l.description, "line_description", 1, "", "record"])
        for col in ("sku", "qty", "uom", "unit_price", "amount", "hs_code", "discount_pct", "tax_rate", "batch"):
            v = getattr(l, col, None)
            if v is not None:
                w.writerow(["line", f"Line {l.line_no} {col}", str(v), str(v), f"line_{col}", 1, "", "record"])
    for e in ent_rows:
        if str(e.entity_type).startswith("core_"):
            continue
        w.writerow(["entity", e.label or "", e.value, e.normalized_value or "", e.entity_type, e.page, str(e.confidence) if e.confidence is not None else "", e.source_engine])

    csv_bytes = buf.getvalue().encode("utf-8-sig")
    return Response(
        content=csv_bytes, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="invoice_{inv.invoice_number}_extracted.csv"'},
    )
