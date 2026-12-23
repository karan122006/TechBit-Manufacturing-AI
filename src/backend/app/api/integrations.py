"""Integrations, import/export, payment-deadline rules, and database backups."""
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org, require_admin_or_controller
from app.config import settings
from app.models.org import Organization
from app.services.integrations import (
    AutoCountConnector, SQLAccountConnector, TallyConnector,
    export_invoices, export_pos, export_suppliers,
    import_pos_from_tabular, import_suppliers_from_tabular,
    to_csv_bytes, to_xlsx_bytes,
)
from app.services.payment_deadlines import check_payment_deadlines, compute_due_date

router = APIRouter(prefix="/integrations", tags=["integrations"])


# ---------------------------------------------------------------------------
# Import endpoints (CSV / Excel)
# ---------------------------------------------------------------------------


@router.post("/import/suppliers", response_model=dict)
async def import_suppliers(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(require_admin_or_controller),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Import suppliers from CSV or Excel (.xlsx)."""
    data = await file.read()
    try:
        result = import_suppliers_from_tabular(db, current_org_id, data, file.filename or "suppliers.csv", current_user.id)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Import failed: {e}")
    return result


@router.post("/import/goods-receipts", response_model=dict)
async def import_goods_receipts(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(require_admin_or_controller),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Import goods receipts (with quality quantities) from CSV or Excel."""
    from app.services.integrations import import_grns_from_tabular
    data = await file.read()
    try:
        result = import_grns_from_tabular(db, current_org_id, data, file.filename or "grns.csv", current_user.id)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Import failed: {e}")
    return result


@router.post("/import/purchase-orders", response_model=dict)
async def import_purchase_orders(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(require_admin_or_controller),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Import purchase orders (with lines) from CSV or Excel (.xlsx)."""
    data = await file.read()
    try:
        result = import_pos_from_tabular(db, current_org_id, data, file.filename or "po.csv", current_user.id)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Import failed: {e}")
    return result


# ---------------------------------------------------------------------------
# Export endpoints (CSV / Excel)
# ---------------------------------------------------------------------------


def _export_response(headers, rows, filename_base: str, fmt: str):
    if fmt.lower() == "xlsx":
        content = to_xlsx_bytes(headers, rows)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"{filename_base}.xlsx"
    else:
        content = to_csv_bytes(headers, rows)
        media_type = "text/csv"
        filename = f"{filename_base}.csv"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/suppliers")
def export_suppliers_route(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    headers, rows = export_suppliers(db, current_org_id)
    return _export_response(headers, rows, "suppliers", fmt)


@router.get("/export/purchase-orders")
def export_pos_route(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    headers, rows = export_pos(db, current_org_id)
    return _export_response(headers, rows, "purchase_orders", fmt)


@router.get("/export/invoices")
def export_invoices_route(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    headers, rows = export_invoices(db, current_org_id)
    return _export_response(headers, rows, "invoices", fmt)


# ---------------------------------------------------------------------------
# Accounting connectors (Tally / AutoCount / SQL Account)
# ---------------------------------------------------------------------------


@router.get("/export/tally/vouchers-xml")
def export_tally_vouchers(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Export purchase invoices in Tally Prime XML format for import into Tally."""
    org = db.query(Organization).filter(Organization.id == current_org_id).first()
    company_name = org.name if org else "TechBit Company"
    xml_bytes = TallyConnector().export_purchase_vouchers(db, current_org_id, company_name)
    return Response(
        content=xml_bytes,
        media_type="application/xml",
        headers={"Content-Disposition": 'attachment; filename="tally_purchase_vouchers.xml"'},
    )


@router.get("/export/autocount/purchase-invoices")
def export_autocount_pi(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Export AutoCount purchase invoice import CSV."""
    data = AutoCountConnector().export_purchase_invoices_csv(db, current_org_id)
    return Response(
        content=data, media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="autocount_purchase_invoices.csv"'},
    )


@router.get("/export/sqlaccount/purchase-invoices")
def export_sqlaccount_pi(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Export SQL Account purchase invoice import CSV."""
    data = SQLAccountConnector().export_purchase_invoices_csv(db, current_org_id)
    return Response(
        content=data, media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="sqlaccount_purchase_invoices.csv"'},
    )


# ---------------------------------------------------------------------------
# Payment-deadline rules (Malaysia pilot)
# ---------------------------------------------------------------------------


deadlines_router = APIRouter(prefix="/payment-deadlines", tags=["payment-deadlines"])


@deadlines_router.post("/check", response_model=dict)
def run_deadline_check(
    max_payment_days: int = 60,
    create_exceptions: bool = True,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Run Malaysia payment-deadline rules (overdue + max payment terms)."""
    return check_payment_deadlines(
        db, current_org_id, max_payment_days=max_payment_days, create_exceptions=create_exceptions
    )


@deadlines_router.get("/due-date", response_model=dict)
def compute_due_date_route(
    invoice_date: str,
    terms: str = "Net 30",
    current_user: Any = Depends(get_current_user),
):
    """Compute due date from invoice date and payment terms."""
    from datetime import date as date_cls
    d = date_cls.fromisoformat(invoice_date)
    due = compute_due_date(d, terms)
    return {"invoice_date": d.isoformat(), "terms": terms, "due_date": due.isoformat() if due else None}


# ---------------------------------------------------------------------------
# Database backup (SQLite)
# ---------------------------------------------------------------------------


admin_router = APIRouter(prefix="/admin", tags=["admin"])


@admin_router.post("/backup", response_model=dict)
def create_database_backup(
    db: Session = Depends(get_db),
    current_user: Any = Depends(require_admin_or_controller),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Create a timestamped backup of the SQLite database inside workspace/backups/."""
    if "sqlite" not in settings.database_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backup only supported on SQLite")

    db_path = Path(settings.database_url.replace("sqlite:///", "")).resolve()
    if not db_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Database file not found")

    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backups_dir / f"techbit_backup_{ts}.db"

    # Use SQLite online backup API for a consistent copy
    import sqlite3
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    return {
        "backup_path": str(dest),
        "created_at": datetime.now().isoformat(),
        "size_bytes": dest.stat().st_size,
    }
