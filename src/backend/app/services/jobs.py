"""Batch invoice processing jobs: queued by the API, run in the API process or by a separate worker.

JOB_RUNNER=inline (local installs): the API runs the job after answering, as before.
JOB_RUNNER=worker (hosted): the API only queues; `python -m app.worker` claims and runs jobs, so
invoice reading never ties up the web workers, and a job interrupted by a restart is picked up again.
A job is resumable: files already done are skipped, and a file whose invoice was already created is
not created twice.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.batch_job import BatchJob
from app.models.invoice import Invoice

log = logging.getLogger("techbit.jobs")

STALE_AFTER = timedelta(minutes=30)  # a running job not touched for this long is taken over


def _set_item(job: BatchJob, doc_id: str, **fields: Any) -> None:
    items = json.loads(job.items_json)
    for it in items:
        if it["doc_id"] == doc_id:
            it.update(fields)
    job.items_json = json.dumps(items)


def run_batch_job(session_factory, job_id: UUID) -> None:
    """Process every file of the job that is not finished yet, each in its own session."""
    from app.services.documents import create_invoice_from_document
    from app.services.invoice_workflow import process_invoice

    with session_factory() as db:
        job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
        if job is None:
            return
        pending = [it for it in json.loads(job.items_json) if it.get("status") not in ("done", "failed")]
        org_id, actor_id = job.org_id, job.actor_id

    for item in pending:
        doc_id = item["doc_id"]
        db: Session = session_factory()
        try:
            job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
            if job is None:
                return
            _set_item(job, doc_id, status="processing")
            job.status = "running"
            job.claimed_at = datetime.now(timezone.utc)
            db.commit()

            invoice = db.query(Invoice).filter(Invoice.document_id == UUID(doc_id), Invoice.org_id == org_id).first()
            if invoice is None:
                invoice = create_invoice_from_document(
                    db=db, org_id=org_id, document_id=UUID(doc_id), manual_overrides=None,
                    actor_id=actor_id, use_llm_fallback=True,
                )
                process_invoice(db, invoice, actor_id)  # never approves; same checks as /process

            db.refresh(job)
            _set_item(job, doc_id, status="done", invoice_id=str(invoice.id),
                      invoice_number=invoice.invoice_number, invoice_status=invoice.status)
            job.done_files += 1
            if job.done_files + job.failed_files >= job.total_files:
                job.status = "completed"
            db.commit()
        except Exception as e:  # one bad file must not stop the others
            db.rollback()
            log.warning("batch job %s file %s failed: %s", job_id, doc_id, e.__class__.__name__)
            job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
            if job is not None:
                job.failed_files += 1
                _set_item(job, doc_id, status="failed", error=str(e)[:300])
                if job.done_files + job.failed_files >= job.total_files:
                    job.status = "completed"
                db.commit()
        finally:
            db.close()


def claim_next_job(db: Session, now: Optional[datetime] = None) -> Optional[UUID]:
    """Take one queued (or abandoned) job for this worker. Two workers never take the same job."""
    now = now or datetime.now(timezone.utc)
    stale = now - STALE_AFTER
    q = (
        db.query(BatchJob)
        .filter(or_(BatchJob.status == "queued",
                    (BatchJob.status == "running") & (BatchJob.claimed_at < stale)))
        .order_by(BatchJob.created_at)
    )
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    job = q.first()
    if job is None:
        db.rollback()
        return None
    # SQLite has no SKIP LOCKED: claim with a conditional update so only one claimer wins
    claimed = (
        db.query(BatchJob)
        .filter(BatchJob.id == job.id, BatchJob.status == job.status,
                or_(BatchJob.claimed_at.is_(None), BatchJob.claimed_at == job.claimed_at))
        .update({BatchJob.status: "running", BatchJob.claimed_at: now}, synchronize_session=False)
    )
    db.commit()
    return job.id if claimed == 1 else None
