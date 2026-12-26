"""Invoice document processing API routes."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status,
)
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_user, get_current_user_org
from app.models.invoice import Document, Invoice, InvoiceField, InvoiceLine
from app.models.exceptions import ExceptionAction, ExceptionRecord
from app.schemas.invoice import (
    InvoiceFieldRead, InvoiceLineRead, InvoiceRead,
)
from app.services.money_format import money_str
from app.services.documents import correct_invoice_field, create_invoice_from_document, save_uploaded_file
from app.services.invoice_status import INV_APPROVED, INV_AWAITING_APPROVAL, INV_EXCEPTION, INV_MATCHING, set_invoice_status  # noqa: F401

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/upload", response_model=dict, status_code=status.HTTP_201_CREATED)
def upload_document(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Upload an invoice document. Stores inside workspace, computes SHA-256."""
    try:
        file_bytes = file.file.read()
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not read uploaded file: {e}",
        )

    content_type = file.content_type or "application/octet-stream"

    try:
        doc = save_uploaded_file(
            db=db,
            org_id=current_org_id,
            filename=file.filename or "upload",
            content_type=content_type,
            file_bytes=file_bytes,
            actor_id=current_user.id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    return {
        "id": str(doc.id),
        "sha256": doc.sha256,
        "mime": doc.mime,
        "original_filename": doc.original_filename,
        "storage_path": doc.storage_path,
        "received_at": doc.received_at.isoformat() if doc.received_at else None,
    }


def _run_batch_job(job_id: UUID, org_id: UUID, items: list[dict], actor_id: UUID):
    """Background task: processes each uploaded file in its own DB session."""
    import json as _json
    from app.database import SessionLocal
    from app.models.batch_job import BatchJob

    # Process sequentially — keeps CPU/GPU light on SME laptops
    for item in items:
        db = SessionLocal()
        try:
            # Load job and mark item processing
            job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
            if not job:
                db.close()
                return
            cur_items = _json.loads(job.items_json)
            for ci in cur_items:
                if ci["doc_id"] == item["doc_id"]:
                    ci["status"] = "processing"
            job.items_json = _json.dumps(cur_items)
            job.status = "running"
            db.commit()

            # Extract fields via pipeline (never auto-approves)
            invoice = create_invoice_from_document(
                db=db, org_id=org_id, document_id=__import__("uuid").UUID(item["doc_id"]),
                manual_overrides=None, actor_id=actor_id, use_llm_fallback=True,
            )

            # Same controls + matching as /process (never approves; po_number-only PO lookup)
            from app.services.invoice_workflow import process_invoice
            process_invoice(db, invoice, actor_id)

            db.refresh(job)
            cur_items = _json.loads(job.items_json)
            for ci in cur_items:
                if ci["doc_id"] == item["doc_id"]:
                    ci["status"] = "done"
                    ci["invoice_id"] = str(invoice.id)
                    ci["invoice_number"] = invoice.invoice_number
                    ci["invoice_status"] = invoice.status
            job.done_files += 1
            job.items_json = _json.dumps(cur_items)
            if job.done_files + job.failed_files >= job.total_files:
                job.status = "completed"
            db.commit()

        except Exception as e:
            db.rollback()
            try:
                job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
                if job:
                    job.failed_files += 1
                    cur_items = _json.loads(job.items_json)
                    for ci in cur_items:
                        if ci["doc_id"] == item["doc_id"]:
                            ci["status"] = "failed"
                            ci["error"] = str(e)[:300]
                    job.items_json = _json.dumps(cur_items)
                    if job.done_files + job.failed_files >= job.total_files:
                        job.status = "completed"
                    db.commit()
            except Exception:
                pass
        finally:
            db.close()


@router.post("/batch-upload", status_code=status.HTTP_202_ACCEPTED)
async def batch_upload_documents(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Upload up to 50 invoices at once; process in background with visible per-file status."""
    import json as _json
    from app.models.batch_job import BatchJob

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files uploaded")
    if len(files) > 50:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Maximum 50 files per batch")

    items: list[dict] = []
    errors: list[dict] = []

    for f in files:
        try:
            content = await f.read()
            doc = save_uploaded_file(
                db=db, org_id=current_org_id, filename=f.filename or "invoice.pdf",
                content_type=f.content_type or "application/pdf", file_bytes=content, actor_id=current_user.id,
            )
            items.append({"filename": f.filename or "invoice.pdf", "doc_id": str(doc.id), "status": "queued"})
        except ValueError as e:
            errors.append({"filename": f.filename, "error": str(e)})

    job = BatchJob(
        org_id=current_org_id, status="queued" if items else "completed",
        total_files=len(items), done_files=0, failed_files=0, items_json=_json.dumps(items),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    if items:
        background_tasks.add_task(_run_batch_job, job.id, current_org_id, items, current_user.id)

    return {"job_id": str(job.id), "queued": len(items), "errors": errors}


@router.get("/batch-jobs/{job_id}")
def get_batch_job(
    job_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Poll batch job progress and per-file invoice status."""
    import json as _json
    from app.models.batch_job import BatchJob

    job = db.query(BatchJob).filter(BatchJob.id == job_id, BatchJob.org_id == current_org_id).first()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch job not found")
    items = _json.loads(job.items_json)
    return {
        "job_id": str(job.id),
        "status": job.status,
        "total_files": job.total_files,
        "done_files": job.done_files,
        "failed_files": job.failed_files,
        "items": items,
    }


@router.post("/{document_id}/extract", response_model=InvoiceRead)
def extract_document(
    document_id: UUID,
    manual_overrides: Optional[dict] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Extract fields from a document and create an Invoice record."""
    # Verify document exists in org
    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.org_id == current_org_id)
        .first()
    )
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    try:
        invoice = create_invoice_from_document(
            db=db,
            org_id=current_org_id,
            document_id=document_id,
            manual_overrides=manual_overrides,
            actor_id=current_user.id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    return _invoice_to_dict(invoice)


@router.get("/{document_id}/page-image")
def get_document_page_image(
    document_id: UUID,
    page: int = 1,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Render a page as PNG via pypdfium2 for review screen highlight overlay."""
    import io
    import pypdfium2 as pdfium
    from PIL import Image
    from fastapi.responses import Response

    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.org_id == current_org_id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    import os
    if not os.path.exists(doc.storage_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk")

    try:
        if doc.mime.startswith("image/") or doc.storage_path.lower().endswith((".png", ".jpg", ".jpeg")):
            im = Image.open(doc.storage_path).convert("RGB")
        else:
            pdf = pdfium.PdfDocument(doc.storage_path)
            if page < 1 or page > len(pdf):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page out of range")
            im = pdf[page - 1].render(scale=150 / 72).to_pil().convert("RGB")
            pdf.close()
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not render page")


@router.get("/{document_id}/file")
def get_document_file(
    document_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Serve uploaded document for side-by-side review (org-scoped)."""
    import os
    from fastapi.responses import FileResponse

    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.org_id == current_org_id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    if not os.path.exists(doc.storage_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk")

    return FileResponse(doc.storage_path, media_type=doc.mime, filename=doc.original_filename or "document")


@router.get("/{document_id}", response_model=dict)
def get_document(
    document_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get document details."""
    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.org_id == current_org_id)
        .first()
    )
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    return {
        "id": str(doc.id),
        "sha256": doc.sha256,
        "mime": doc.mime,
        "original_filename": doc.original_filename,
        "received_at": doc.received_at.isoformat() if doc.received_at else None,
    }


@router.get("", response_model=List[dict])
def list_documents(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List documents for the current organization."""
    docs = db.query(Document).filter(Document.org_id == current_org_id).all()
    return [
        {
            "id": str(d.id),
            "sha256": d.sha256,
            "mime": d.mime,
            "original_filename": d.original_filename,
            "received_at": d.received_at.isoformat() if d.received_at else None,
        }
        for d in docs
    ]


@router.post("/upload-and-process", response_model=dict, status_code=status.HTTP_201_CREATED)
async def upload_and_process(
    file: UploadFile = File(...),
    invoice_number: str = Form(...),
    total: float = Form(...),
    po_id: Optional[UUID] = Form(None),
    supplier_id: Optional[UUID] = Form(None),
    qty: Optional[float] = Form(None),
    unit_price: Optional[float] = Form(None),
    uom: str = Form("pieces"),
    description: str = Form("Invoice line"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Complete vertical slice in one call: upload -> extract -> link -> match -> exceptions.

    Never auto-approves — status reflects match outcome.
    """
    from app.services.matching import match_invoice, generate_exceptions_from_match
    from app.services.purchase_order import get_purchase_order

    file_bytes = await file.read()
    content_type = file.content_type or "application/pdf"

    try:
        doc = save_uploaded_file(
            db=db,
            org_id=current_org_id,
            filename=file.filename or "invoice.pdf",
            content_type=content_type,
            file_bytes=file_bytes,
            actor_id=current_user.id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # Resolve supplier from PO if not given
    resolved_supplier_id = supplier_id
    if po_id and not resolved_supplier_id:
        po = get_purchase_order(db, po_id, current_org_id)
        if po:
            resolved_supplier_id = po.supplier_id

    # Create invoice via extraction pipeline
    invoice = create_invoice_from_document(
        db=db,
        org_id=current_org_id,
        document_id=doc.id,
        manual_overrides={
            "invoice_number": invoice_number,
            "total": f"{total:.2f}",
        },
        actor_id=current_user.id,
    )

    # Set supplier and PO link and explicit totals (pure Decimal)
    invoice.supplier_id = resolved_supplier_id
    invoice.po_id = po_id
    invoice.total = Decimal(str(total))
    invoice.tax = Decimal(str(invoice.tax or 0))
    invoice.subtotal = invoice.total - invoice.tax

    # Replace auto-extracted lines with the explicit caller-supplied line (avoid duplicate lines)
    db.query(InvoiceLine).filter(InvoiceLine.invoice_id == invoice.id).delete(synchronize_session=False)
    db.flush()

    po_line_id = None
    if po_id:
        po = get_purchase_order(db, po_id, current_org_id)
        if po and po.lines:
            po_line_id = po.lines[0].id

    line_qty = qty if qty is not None else 0
    line_price = unit_price if unit_price is not None else (total / line_qty if line_qty else 0)

    line = InvoiceLine(
        invoice_id=invoice.id,
        line_no=1,
        description=description,
        qty=Decimal(str(line_qty)),
        uom=uom,
        unit_price=Decimal(str(line_price)),
        amount=Decimal(str(total)),
        po_line_id=po_line_id,
    )
    db.add(line)
    set_invoice_status(invoice, INV_MATCHING)
    db.commit()

    # Run deterministic matching
    match_result = match_invoice(db=db, invoice=invoice, actor_id=current_user.id)

    # Generate exceptions (never auto-approve)
    exceptions = []
    if match_result.verdict != "clean":
        set_invoice_status(invoice, INV_EXCEPTION)
        exceptions = generate_exceptions_from_match(
            db=db, invoice=invoice, match_result=match_result, actor_id=current_user.id
        )
    else:
        # Clean match goes to awaiting approval (never auto-approves) — unless a control exception
        # from upload (supplier, tax, extraction, duplicate) is still open.
        from app.services.documents import sync_control_status_before_match
        set_invoice_status(invoice, sync_control_status_before_match(db, invoice) or INV_AWAITING_APPROVAL)

    db.commit()

    return {
        "invoice": {
            "id": str(invoice.id),
            "invoice_number": invoice.invoice_number,
            "total": money_str(invoice.total),
            "status": invoice.status,
        },
        "match": {
            "verdict": match_result.verdict,
            "expected_total": money_str(match_result.expected_total),
            "amount_at_risk": money_str(match_result.amount_at_risk),
            "lines_verified": match_result.lines_verified,
            "lines_total": match_result.lines_total,
        },
        "exceptions_created": len(exceptions),
    }


# Separate router for invoices (field correction, listing, getting)
invoice_router = APIRouter(prefix="/invoices", tags=["invoices"])


@invoice_router.get("", response_model=List[dict])
def list_invoices(
    status: Optional[str] = None,
    filter_mode: Optional[str] = None,
    due_within_days: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """List invoices for the current organization with optional filters for dashboard drill-down."""
    from datetime import date, timedelta
    from decimal import Decimal
    from app.services.payments import get_invoice_payments_total

    query = db.query(Invoice).filter(Invoice.org_id == current_org_id)
    if status:
        query = query.filter(Invoice.status == status)
    invoices = query.order_by(Invoice.created_at.desc()).all()

    today = date.today()
    out = []
    for inv in invoices:
        paid = get_invoice_payments_total(db, inv.id)
        total = Decimal(str(inv.total or 0))
        remaining = max(total - paid, Decimal("0"))

        if filter_mode == "payables" and (inv.status in ("paid", "rejected") or remaining <= 0):
            continue
        if filter_mode == "overdue":
            if not (inv.due_date and inv.due_date < today and remaining > Decimal("0") and inv.status not in ("paid", "rejected")):
                continue
        if filter_mode == "approved":
            if inv.status not in ("approved", "partially_paid"):
                continue

        if due_within_days is not None:
            if not (inv.due_date and today <= inv.due_date <= today + timedelta(days=due_within_days) and remaining > Decimal("0")):
                continue

        d = _invoice_to_dict(inv)
        d["paid_amount"] = money_str(paid)
        d["remaining_amount"] = money_str(remaining)
        out.append(d)
    return out


@invoice_router.post("/{invoice_id}/process", response_model=dict)
def process_invoice_flow(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Run controls + matching + exception generation. Sets invoice to exception or awaiting_approval.

    NEVER auto-approves — clean invoices go to awaiting_approval for a human to approve.
    """
    from app.services.invoice_workflow import WorkflowError, process_invoice

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    try:
        return process_invoice(db, inv, current_user.id)
    except WorkflowError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@invoice_router.post("/{invoice_id}/approve", response_model=dict)
def approve_invoice_human(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Human-only approval with role and limit checks. Nothing is auto-approved."""
    from app.models.user import UserMembership
    from app.services.invoice_workflow import WorkflowError, approve_invoice

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    membership = db.query(UserMembership).filter(
        UserMembership.user_id == current_user.id, UserMembership.org_id == current_org_id
    ).first()
    role = membership.role if membership else current_user.role
    try:
        approve_invoice(db, inv, current_user.id, role)
    except WorkflowError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    return {"invoice_id": str(inv.id), "status": inv.status, "approved_by": str(current_user.id), "role": role}


def _member_role(db: Session, user: Any, org_id: UUID) -> str:
    from app.models.user import UserMembership
    m = db.query(UserMembership).filter(UserMembership.user_id == user.id, UserMembership.org_id == org_id).first()
    return m.role if m else "viewer"


@invoice_router.get("/{invoice_id}/decision", response_model=dict)
def get_payment_decision(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """What the invoice claims vs what we know (PO, goods received, controls) and what to pay."""
    from app.services.payment_decision import build_decision

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    return build_decision(db, inv, _member_role(db, current_user, current_org_id))


@invoice_router.post("/{invoice_id}/decision", response_model=dict)
def post_payment_decision(
    invoice_id: UUID,
    body: dict,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Carry out a decision: process | approve_full | approve_partial | hold_all."""
    from app.services.payment_decision import DecisionError, decide

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    try:
        return decide(db, inv, current_user.id, _member_role(db, current_user, current_org_id),
                      str(body.get("action") or ""), body.get("comment"))
    except DecisionError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# Tests replace this with a fake MyInvois; None = the real API with the server's credentials.
einvoice_client_factory = None


def _einvoice_error(e: Any) -> HTTPException:
    code = 400 if e.status in (0, 400, 404, 403) else 502
    return HTTPException(status_code=code if e.status else 502, detail={"code": e.code, "message": e.message})


@invoice_router.get("/{invoice_id}/einvoice", response_model=dict)
def get_einvoice(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """What TechBit knows about this invoice's e-invoice and the 72-hour rejection window."""
    from app.services.einvoice import summary

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    return summary(db, inv)


@invoice_router.post("/{invoice_id}/einvoice/check", response_model=dict)
def check_einvoice(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Look the e-invoice up on MyInvois and compare it with the invoice and supplier records."""
    from app.services.einvoice import check
    from app.services.myinvois import MyInvoisError

    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    try:
        return check(db, inv, einvoice_client_factory)
    except MyInvoisError as e:
        raise _einvoice_error(e)


@invoice_router.post("/{invoice_id}/einvoice/reject", response_model=dict)
def reject_einvoice(
    invoice_id: UUID,
    body: dict,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Ask the supplier, via MyInvois, to cancel a wrong e-invoice (admin, controller or manager)."""
    from app.services.einvoice import reject
    from app.services.myinvois import MyInvoisError

    if _member_role(db, current_user, current_org_id) not in ("admin", "controller", "manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin, controller or manager role required")
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == current_org_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    try:
        return reject(db, inv, current_user.id, str(body.get("reason") or ""), einvoice_client_factory)
    except MyInvoisError as e:
        raise _einvoice_error(e)


@invoice_router.get("/{invoice_id}", response_model=dict)
def get_invoice(
    invoice_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Get an invoice with lines and fields."""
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
    d = _invoice_to_dict(invoice)
    from app.models.extraction import ExtractedEntity
    ent_rows = (
        db.query(ExtractedEntity)
        .filter(ExtractedEntity.invoice_id == invoice.id)
        .order_by(ExtractedEntity.entity_type, ExtractedEntity.label, ExtractedEntity.page)
        .all()
    )
    entities = [
        {
            "id": str(e.id), "label": e.label, "value": e.value, "normalized_value": e.normalized_value,
            "entity_type": e.entity_type, "type": e.entity_type, "page": e.page, "bbox": e.bbox,
            "confidence": float(e.confidence) if e.confidence is not None else None,
            "source_engine": e.source_engine,
        }
        for e in ent_rows
    ]
    d["entities"] = entities
    d["extra_fields"] = [e for e in entities if not str(e["entity_type"]).startswith("core_")]
    return d


@invoice_router.put("/{invoice_id}/fields/{field_name}", response_model=dict)
def update_invoice_field(
    invoice_id: UUID,
    field_name: str,
    value: str,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Manually correct an extracted invoice field."""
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

    # Item 2: field-edit role check — only clerk/manager/controller/admin (viewer -> 403)
    from app.models.user import UserMembership
    membership = (
        db.query(UserMembership)
        .filter(UserMembership.user_id == current_user.id, UserMembership.org_id == current_org_id)
        .first()
    )
    edit_role = membership.role if membership else current_user.role
    if edit_role not in ("clerk", "manager", "controller", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{edit_role}' is not permitted to edit invoice fields",
        )

    # Convert value types appropriately
    converted_value = value
    if field_name in ("total", "tax", "subtotal"):
        from decimal import Decimal
        converted_value = Decimal(str(value))
    elif field_name in ("invoice_date", "due_date"):
        from datetime import date
        converted_value = date.fromisoformat(value)

    field = correct_invoice_field(
        db=db,
        invoice_id=invoice_id,
        field_name=field_name,
        new_value=converted_value,
        actor_id=current_user.id,
    )

    return {
        "id": str(field.id),
        "field": field.field,
        "value": field.value,
        "confidence": float(field.confidence),
        "source": field.source,
        "version": field.version,
        "validation_status": field.validation_status,
    }


@invoice_router.put("/{invoice_id}/lines/{line_id}/po-line", response_model=dict)
def link_invoice_line_to_po_line(
    invoice_id: UUID,
    line_id: UUID,
    po_line_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
    current_org_id: UUID = Depends(get_current_user_org),
):
    """Link an invoice line to a PO line for matching."""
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
    line = (
        db.query(InvoiceLine)
        .filter(InvoiceLine.id == line_id, InvoiceLine.invoice_id == invoice_id)
        .first()
    )
    if not line:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice line not found",
        )
    line.po_line_id = po_line_id
    db.commit()
    return {"line_id": str(line.id), "po_line_id": str(line.po_line_id)}


def _invoice_to_dict(invoice: Invoice) -> dict:
    """Convert Invoice ORM object to dict (queries lines & fields explicitly via session)."""
    from sqlalchemy.orm import object_session

    db = object_session(invoice)
    line_rows = (
        db.query(InvoiceLine).filter(InvoiceLine.invoice_id == invoice.id).order_by(InvoiceLine.line_no).all()
        if db is not None else []
    )
    field_rows = (
        db.query(InvoiceField).filter(InvoiceField.invoice_id == invoice.id).order_by(InvoiceField.field, InvoiceField.version).all()
        if db is not None else []
    )

    lines = [
        {
            "id": str(ln.id),
            "line_no": ln.line_no,
            "description": ln.description,
            "sku": ln.sku,
            "qty": float(ln.qty) if ln.qty is not None else None,
            "uom": ln.uom,
            "unit_price": money_str(ln.unit_price),
            "amount": money_str(ln.amount),
            "unit_price_str": money_str(ln.unit_price),
            "po_line_id": str(ln.po_line_id) if ln.po_line_id else None,
            "hs_code": getattr(ln, "hs_code", None),
            "discount_pct": str(ln.discount_pct) if getattr(ln, "discount_pct", None) is not None else None,
            "tax_rate": str(ln.tax_rate) if getattr(ln, "tax_rate", None) is not None else None,
            "batch": getattr(ln, "batch", None),
        }
        for ln in line_rows
    ]

    fields = [
        {
            "id": str(f.id),
            "field": f.field,
            "value": f.value,
            "confidence": float(f.confidence) if f.confidence is not None else None,
            "bbox": f.bbox,
            "source": f.source,
            "version": f.version,
            "validation_status": f.validation_status,
        }
        for f in field_rows
    ]

    exc_rows = (
        db.query(ExceptionRecord).filter(ExceptionRecord.invoice_id == invoice.id).all()
        if db is not None else []
    )
    exc_list = [
        {
            "id": str(e.id), "type": e.type, "status": e.status, "reason": e.reason,
            "amount_at_risk": money_str(e.amount_at_risk or 0), "assigned_role": e.assigned_role,
            "recommended_resolution": e.recommended_resolution,
        }
        for e in sorted(exc_rows, key=lambda e: (0 if e.status not in ("resolved", "rejected") else 1, e.created_at or datetime.min))
    ]

    return {
        "id": str(invoice.id),
        "org_id": str(invoice.org_id),
        "document_id": str(invoice.document_id),
        "exceptions": exc_list,
        "payment_terms": invoice.payment_terms,
        "tax_rate": str(invoice.tax_rate) if invoice.tax_rate is not None else None,
        "tax_country": getattr(invoice, "tax_country", None),
        "tax_currency": getattr(invoice, "tax_currency", None),
        "jurisdiction_confidence": str(invoice.jurisdiction_confidence) if getattr(invoice, "jurisdiction_confidence", None) is not None else None,
        "jurisdiction_evidence": __import__("json").loads(invoice.jurisdiction_evidence) if getattr(invoice, "jurisdiction_evidence", None) else [],
        "supplier_id": str(invoice.supplier_id) if invoice.supplier_id else None,
        "po_id": str(invoice.po_id) if invoice.po_id else None,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "currency": invoice.currency,
        "invoice_number_norm": invoice.invoice_number_norm,
        "freight": money_str(invoice.freight or 0),
        "total": money_str(invoice.total),
        "tax": money_str(invoice.tax or 0),
        "subtotal": money_str(invoice.subtotal),
        "status": invoice.status,
        "doc_confidence": float(invoice.doc_confidence) if invoice.doc_confidence is not None else None,
        "gate_passed": invoice.gate_passed,
        "lines": lines,
        "fields": fields,
    }
