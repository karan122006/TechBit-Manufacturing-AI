"""Background worker for batch invoice processing (hosted mode, JOB_RUNNER=worker).

    python -m app.worker
Runs until stopped. Several workers can run side by side; each job is taken by one of them.
"""
import logging
import signal
import time

from app.database import SessionLocal, init_db
from app.services.jobs import claim_next_job, run_batch_job

log = logging.getLogger("techbit.worker")
_stop = False


def _handle(signum, frame):  # noqa: ARG001
    global _stop
    _stop = True


def run_once() -> bool:
    """Claim and run one job. Returns False when there was nothing to do."""
    with SessionLocal() as db:
        job_id = claim_next_job(db)
    if job_id is None:
        return False
    log.info("running batch job %s", job_id)
    run_batch_job(SessionLocal, job_id)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    from app.config import settings

    if not settings.is_production:
        init_db()  # local installs; in production the API applies migrations and the worker waits for it
    log.info("worker started")
    while not _stop:
        try:
            if not run_once():
                time.sleep(2)
        except Exception:  # keep the worker alive; the job stays claimable after STALE_AFTER
            log.exception("worker loop error")
            time.sleep(5)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
