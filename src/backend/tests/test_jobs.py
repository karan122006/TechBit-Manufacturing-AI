"""Batch jobs: queued for a worker in hosted mode, resumable, claimed by one worker only."""
from __future__ import annotations

import io
import json
from uuid import UUID

from reportlab.pdfgen import canvas
from sqlalchemy.orm import sessionmaker

import app.worker as worker
from app.config import settings
from app.models.batch_job import BatchJob
from app.models.invoice import Invoice
from app.services.jobs import claim_next_job, run_batch_job
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _pdf(n: int) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for y, t in ((790, "Mega Fasteners Sdn Bhd"), (770, f"Invoice No: INV-JOB-{n}"), (700, "Bolt M8 100 pieces 0.50 50.00"),
                 (670, "Total: RM 50.00")):
        c.drawString(40, y, t)
    c.save()
    return buf.getvalue()


def _upload(client, headers, count=2):
    files = [("files", (f"j{i}.pdf", _pdf(i), "application/pdf")) for i in range(count)]
    r = client.post("/api/v1/documents/batch-upload", files=files, headers=headers)
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def test_worker_mode_queues_and_the_worker_runs_it(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    monkeypatch.setattr(settings, "job_runner", "worker")
    job_id = _upload(client, headers)
    assert client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers).json()["status"] == "queued"

    monkeypatch.setattr(worker, "SessionLocal", S)
    assert worker.run_once() is True
    d = client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers).json()
    assert d["status"] == "completed" and d["done_files"] == 2, d
    assert worker.run_once() is False  # nothing left


def test_an_interrupted_job_resumes_without_duplicating_invoices(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    monkeypatch.setattr(settings, "job_runner", "worker")
    job_id = UUID(_upload(client, headers, count=2))
    run_batch_job(S, job_id)  # first run finishes both
    with S() as db:
        job = db.query(BatchJob).filter(BatchJob.id == job_id).one()
        items = json.loads(job.items_json)
        # pretend the runner died after creating the second invoice but before marking it done
        items[1]["status"] = "processing"
        job.items_json, job.done_files, job.status = json.dumps(items), 1, "running"
        db.commit()
        before = db.query(Invoice).count()
    run_batch_job(S, job_id)
    with S() as db:
        assert db.query(Invoice).count() == before
        job = db.query(BatchJob).filter(BatchJob.id == job_id).one()
        assert job.status == "completed" and job.done_files == 2


def test_two_claimers_never_take_the_same_job(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    monkeypatch.setattr(settings, "job_runner", "worker")
    _upload(client, headers, count=1)
    with S() as a, S() as b:
        first = claim_next_job(a)
        second = claim_next_job(b)
    assert first is not None and second is None


def test_inline_mode_still_processes_in_the_api(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    job_id = _upload(client, headers, count=1)
    d = client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers).json()
    assert d["status"] == "completed" and d["done_files"] == 1
