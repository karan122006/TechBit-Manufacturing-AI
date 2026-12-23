"""One-off script: re-check invoice controls on a SQLite DB (backs up & verifies backup FIRST).

Usage (from src/backend with local .venv activated):
    python scripts/recheck_invoice_controls.py
    python scripts/recheck_invoice_controls.py --db <path_to_db> --report <path_to_json>

Never deletes rows. Back up happens via SQLite online backup API BEFORE any migration or update.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-run supplier, tax, duplicate, and gate checks and revert PO quantities on failures.")
    parser.add_argument("--db", default=str(BACKEND_DIR / "techbit.db"), help="Path to SQLite DB (default: src/backend/techbit.db)")
    parser.add_argument("--report", default=None, help="Output JSON report path")
    args = parser.parse_args()

    db_path = Path(args.db).resolve()
    if not db_path.exists():
        raise SystemExit(f"Database file not found: {db_path}")

    # 1. BACK UP FIRST (before any import that touches DB or runs init_db migrations)
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    bak_path = backups_dir / f"{db_path.stem}_pre_recheck_{ts}.db"

    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(bak_path))
    with dst:
        src.backup(dst)

    chk = sqlite3.connect(str(bak_path))
    integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
    bak_inv_count = chk.execute("SELECT COUNT(1) FROM invoices").fetchone()[0]
    chk.close()
    src_inv_count = src.execute("SELECT COUNT(1) FROM invoices").fetchone()[0]
    src.close()

    if integrity != "ok" or bak_inv_count != src_inv_count:
        raise SystemExit(f"Backup verification failed (integrity={integrity}, rows {bak_inv_count} vs {src_inv_count}) — aborting before any write!")

    print(f"Backup verified BEFORE any DB write: {bak_path} (invoices={bak_inv_count}, integrity=ok)", flush=True)

    # 2. Now bind app settings/engine to target DB and apply safe additive migrations
    from app.config import settings
    settings.database_url = f"sqlite:///{db_path.as_posix()}"

    import app.database as dbmod
    import importlib
    importlib.reload(dbmod)
    import app.models  # noqa: F401 — ensure all models registered before create_all
    dbmod.init_db()

    from sqlalchemy.orm import sessionmaker
    from app.services.recheck_controls import run_controls_recheck

    Session = sessionmaker(bind=dbmod.engine)
    db = Session()
    try:
        summary = run_controls_recheck(db, actor_id=None)
    finally:
        db.close()

    summary["backup_path"] = str(bak_path)
    summary["db_path"] = str(db_path)
    summary["ran_at"] = datetime.now(timezone.utc).isoformat()

    default_report = BACKEND_DIR.parent / "data" / "stage2_live_recheck_report.json"
    # Store reports under workspace docs when running on default live DB, or next to report arg
    project_docs = BACKEND_DIR.parent.parent / "docs"
    report_path = Path(args.report).resolve() if args.report else (project_docs / "stage2_live_recheck_report.json" if db_path == (BACKEND_DIR / "techbit.db").resolve() else default_report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print(json.dumps({
        "scanned_count": summary["scanned_count"],
        "paid_or_rejected_skipped_count": summary["paid_or_rejected_skipped_count"],
        "failed_count": summary["failed_count"],
        "passed_count": summary["passed_count"],
        "new_exceptions_created_count": summary["new_exceptions_created_count"],
        "status_changes_count": len(summary["status_changes"]),
        "po_quantity_changes_count": len(summary["po_quantity_changes"]),
        "backup_path": summary["backup_path"],
        "report_path": str(report_path),
    }, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
