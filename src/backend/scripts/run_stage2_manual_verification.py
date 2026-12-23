"""Run the six Stage 2 manual test invoices through real upload + background batch API.

Uses isolated copies of techbit.db inside .manual_verify/ (removed at end) — never modifies techbit.db.
Cleans prior manual-test rows for invoice numbers SCAN-202612-002 / SCAN-202612-003 on the TEMP copies
only (from user's earlier pre-Stage-2 manual uploads) so each test file is measured against clean master data.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database as dbmod
from app.api.deps import get_db
from app.config import settings
from app.main import app
ROOT_DIR = BACKEND_DIR.parent.parent
WORK_DIR = ROOT_DIR / ".manual_verify"
MT_DIR = ROOT_DIR / "src" / "data" / "manual_tests"

FILES_ORDER = [
    "SCAN-202612-002.pdf",
    "SCAN-202612-002_scanned.pdf",
    "SCAN-202612-002_photo.jpg",
    "SCAN-202612-003.pdf",
    "SCAN-202612-003_scanned.pdf",
    "SCAN-202612-003_photo.jpg",
]


def _make_clean_copy(dst_db: Path) -> None:
    shutil.copy2(BACKEND_DIR / "techbit.db", dst_db)
    conn = sqlite3.connect(str(dst_db))
    inv_ids = [r[0] for r in conn.execute("SELECT id FROM invoices WHERE invoice_number IN ('SCAN-202612-002','SCAN-202612-003')").fetchall()]
    for iid in inv_ids:
        conn.execute("DELETE FROM exceptions WHERE invoice_id = ?", (iid,))
        conn.execute("DELETE FROM invoice_lines WHERE invoice_id = ?", (iid,))
        conn.execute("DELETE FROM invoice_fields WHERE invoice_id = ?", (iid,))
        conn.execute("DELETE FROM payment_records WHERE invoice_id = ?", (iid,))
        mrs = [r[0] for r in conn.execute("SELECT id FROM match_results WHERE invoice_id = ?", (iid,)).fetchall()]
        for mid in mrs:
            conn.execute("DELETE FROM match_line_results WHERE match_result_id = ?", (mid,))
        conn.execute("DELETE FROM match_results WHERE invoice_id = ?", (iid,))
        conn.execute("DELETE FROM invoices WHERE id = ?", (iid,))
    conn.commit()
    conn.close()


def _client_for_case(case_dir: Path) -> tuple[TestClient, Path]:
    case_dir.mkdir(parents=True, exist_ok=True)
    db_path = case_dir / "case.db"
    _make_clean_copy(db_path)

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    S = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    orig_session_local = dbmod.SessionLocal
    orig_db_url = settings.database_url
    dbmod.SessionLocal = S
    settings.database_url = f"sqlite:///{db_path}"

    def override_get_db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    # Stash cleanup info on client for teardown
    client._techbit_cleanup = (engine, orig_session_local, orig_db_url)  # type: ignore[attr-defined]
    return client, db_path


def _close_client(client: TestClient) -> None:
    engine, orig_session_local, orig_db_url = client._techbit_cleanup  # type: ignore[attr-defined]
    app.dependency_overrides.pop(get_db, None)
    dbmod.SessionLocal = orig_session_local
    settings.database_url = orig_db_url
    engine.dispose()


def _upload_files(client: TestClient, files_names: list[str]) -> list[str]:
    r = client.post("/api/v1/auth/login", json={"email": "demo@perdana.com", "password": "demo123"})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    payloads = []
    for fn in files_names:
        p = MT_DIR / fn
        mime = "image/jpeg" if fn.lower().endswith(".jpg") else "application/pdf"
        payloads.append(("files", (fn, p.read_bytes(), mime)))

    r_up = client.post("/api/v1/documents/batch-upload", files=payloads, headers=headers)
    assert r_up.status_code == 202, r_up.text
    job_id = r_up.json()["job_id"]
    job = client.get(f"/api/v1/documents/batch-jobs/{job_id}", headers=headers).json()
    assert job["status"] == "completed", f"Batch job did not complete: {job}"

    sup_map = {s["id"]: s["display_name"] for s in client.get("/api/v1/suppliers/", headers=headers).json()}
    po_map = {p["id"]: p["po_number"] for p in client.get("/api/v1/purchase-orders/", headers=headers).json()}

    out = []
    for item, fn in zip(job["items"], files_names):
        inv_id = item.get("invoice_id")
        if not inv_id:
            out.append({"file": fn, "error": item.get("error") or "no invoice created", "job_item_status": item.get("status")})
            continue
        inv = client.get(f"/api/v1/invoices/{inv_id}", headers=headers).json()
        exs = client.get(f"/api/v1/exceptions?invoice_id={inv_id}", headers=headers).json()

        latest_fields: dict = {}
        for f in inv.get("fields", []):
            fn_key = f["field"]
            if fn_key not in latest_fields or f.get("version", 1) > latest_fields[fn_key].get("version", 1):
                latest_fields[fn_key] = f
        field_vals = {k: v.get("value") for k, v in latest_fields.items()}

        out.append({
            "file": fn,
            "read_fields": {
                "invoice_number": field_vals.get("invoice_number"),
                "supplier_name": field_vals.get("supplier_name"),
                "po_number": field_vals.get("po_number"),
                "invoice_date": field_vals.get("invoice_date"),
                "due_date": field_vals.get("due_date"),
                "payment_terms": inv.get("payment_terms") or field_vals.get("payment_terms"),
                "subtotal": inv.get("subtotal"),
                "tax": inv.get("tax"),
                "total": inv.get("total"),
            },
            "lines_count": len(inv.get("lines") or []),
            "linked_supplier": sup_map.get(inv.get("supplier_id")) if inv.get("supplier_id") else None,
            "linked_supplier_id": inv.get("supplier_id"),
            "linked_po": po_map.get(inv.get("po_id")) if inv.get("po_id") else None,
            "final_status": inv.get("status"),
            "total": inv.get("total"),
            "exceptions": [
                {"type": e["type"], "status": e["status"], "assigned_role": e.get("assigned_role"), "reason": e.get("reason")}
                for e in exs
            ],
            "exception_types": sorted({e["type"] for e in exs}),
        })
    return out


def main():
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    results = {"individual": {}, "sequential": []}
    try:
        for idx, fn in enumerate(FILES_ORDER):
            print(f"Running individual upload for {fn}...", flush=True)
            client, _ = _client_for_case(WORK_DIR / f"case_{idx}")
            try:
                res = _upload_files(client, [fn])[0]
                results["individual"][fn] = res
                print("  -> status:", res.get("final_status"), "| sup:", res.get("linked_supplier"), "| po:", res.get("linked_po"), "| exc:", res.get("exception_types"), flush=True)
            finally:
                _close_client(client)

        print("Running sequential upload of all 6 in one batch...", flush=True)
        client, _ = _client_for_case(WORK_DIR / "seq")
        try:
            seq = _upload_files(client, FILES_ORDER)
            results["sequential"] = seq
            for r in seq:
                print("  seq ->", r.get("file"), "status:", r.get("final_status"), "exc:", r.get("exception_types"), flush=True)
        finally:
            _close_client(client)
    finally:
        shutil.rmtree(WORK_DIR, ignore_errors=True)

    out_path = ROOT_DIR / "docs" / "stage2_manual_test_results.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Saved results to", out_path)


if __name__ == "__main__":
    main()
