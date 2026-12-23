"""Playwright end-to-end test for the main TechBit journey (Step 4).

Flow exercised through the real browser UI and real FastAPI + SQLite backend:
  login -> upload invoice PDF (batch upload) -> review (bbox evidence highlight + confirm)
  -> match -> exception (price variance) -> human approve (exception + invoice approval)
  -> pay -> verified paid status, payment record, and zero open exceptions via API.

Isolation & workspace rules:
  - Uses a throwaway SQLite DB + uploads directory inside <project>/.e2e_tmp (never touches techbit.db).
  - Starts its own backend (uvicorn) and frontend (vite preview) on free localhost ports.
  - Uses Chromium from <project>/.playwright-browsers via process-level PLAYWRIGHT_BROWSERS_PATH.

Run directly:
    cd src/backend
    .venv\\Scripts\\Activate.ps1
    python tests/e2e/test_main_journey.py

Or via pytest (skipped by default so unit test runs stay fast):
    $env:RUN_E2E = "1"
    python -m pytest tests/e2e/test_main_journey.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

import httpx2 as httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"
PROJECT_ROOT = BACKEND_DIR.parent.parent
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
E2E_DIR = PROJECT_ROOT / ".e2e_tmp"
BROWSERS_PATH = PROJECT_ROOT / ".playwright-browsers"

E2E_EMAIL = "e2e_admin@techbit.example"
E2E_PASSWORD = "e2e-pass-123"
INV_NO = "INV-E2E-9001"
PO_NO = "PO-E2E-001"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _write_test_pdf(pdf_path: Path) -> None:
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(pdf_path))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, 795, "Berjaya Precision Parts Sdn Bhd")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, 770, "TAX INVOICE")
    c.setFont("Helvetica", 10)
    c.drawString(40, 748, f"Invoice No: {INV_NO}")
    c.drawString(40, 730, "Date: 2026-12-15")
    c.drawString(40, 712, "Due Date: 2027-01-14")
    c.drawString(40, 694, f"PO No: {PO_NO}")
    c.drawString(40, 660, "Description Qty UOM Unit Price Amount")
    # PO price is 10.00; billed price is 12.00 -> deliberate price variance (RM 200 held)
    c.drawString(40, 640, "Brake Pad Set Front 100 pieces 12.00 1200.00")
    c.drawString(40, 610, "Subtotal: RM 1200.00")
    c.drawString(40, 590, "Total: RM 1200.00")
    c.save()


def _seed_via_api(api_base: str) -> dict:
    with httpx.Client(timeout=30.0) as client:
        r = client.post(f"{api_base}/auth/register", json={
            "email": E2E_EMAIL, "full_name": "E2E Controller", "password": E2E_PASSWORD, "role": "admin",
        })
        assert r.status_code in (200, 201), f"Register failed: {r.status_code} {r.text}"
        r = client.post(f"{api_base}/auth/login", json={"email": E2E_EMAIL, "password": E2E_PASSWORD})
        r.raise_for_status()
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        r = client.post(f"{api_base}/orgs/", json={"slug": "e2e-mfg", "name": "E2E Manufacturing Sdn Bhd"}, headers=headers)
        assert r.status_code in (200, 201), r.text
        r = client.post(f"{api_base}/suppliers/", json={"display_name": "Berjaya Precision Parts Sdn Bhd"}, headers=headers)
        assert r.status_code == 201, r.text
        sup_id = r.json()["id"]

        r = client.post(f"{api_base}/purchase-orders/", json={
            "supplier_id": sup_id, "po_number": PO_NO, "ordered_at": "2026-12-10",
            "total_amount": 1000, "lines": [{
                "line_no": 1, "description": "Brake Pad Set Front", "sku": "BP-F201",
                "qty_ordered": 100, "uom": "pieces", "unit_price": 10, "amount": 1000,
            }],
        }, headers=headers)
        assert r.status_code == 201, r.text
        po = r.json()
        po_id, po_line_id = po["id"], po["lines"][0]["id"]
        r = client.post(f"{api_base}/purchase-orders/{po_id}/issue", headers=headers)
        assert r.status_code == 200, r.text

        r = client.post(f"{api_base}/goods-receipts/", json={
            "po_id": po_id, "grn_number": "GRN-E2E-001", "received_at": "2026-12-11T08:00:00",
            "lines": [{"po_line_id": po_line_id, "qty_received": 100, "uom": "pieces"}],
        }, headers=headers)
        assert r.status_code == 201, r.text
        grn = r.json()
        r = client.post(f"{api_base}/goods-receipts/{grn['id']}/quality-inspections", json={
            "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 100, "qty_accepted": 100,
            "qty_rejected": 0, "qty_pending": 0,
        }, headers=headers)
        assert r.status_code == 201, r.text

        return {"token": token, "headers": headers, "po_id": po_id}


def _wait_http_ok(url: str, timeout_s: float = 45.0) -> None:
    deadline = time.time() + timeout_s
    last_err = None
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=3.0)
            if r.status_code == 200:
                return
        except Exception as e:
            last_err = e
        time.sleep(0.5)
    raise RuntimeError(f"Server did not become ready at {url}: {last_err}")


def _terminate_proc(proc: subprocess.Popen) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
        except Exception:
            pass


def run_journey(skip_build: bool = False) -> dict:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    if not BROWSERS_PATH.exists():
        raise RuntimeError(
            f"Chromium not found at {BROWSERS_PATH}. Run with PLAYWRIGHT_BROWSERS_PATH={BROWSERS_PATH}: "
            f"python -m playwright install chromium"
        )
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_PATH)

    from playwright.sync_api import sync_playwright

    # Clean isolated workspace directory inside project root
    if E2E_DIR.exists():
        shutil.rmtree(E2E_DIR, ignore_errors=True)
    E2E_DIR.mkdir(parents=True, exist_ok=True)

    be_port, fe_port = _free_port(), _free_port()
    db_file = E2E_DIR / "e2e.db"
    e2e_db_url = f"sqlite:///{db_file.as_posix()}"
    api_base = f"http://127.0.0.1:{be_port}/api/v1"
    web_base = f"http://127.0.0.1:{fe_port}"

    be_proc = fe_proc = None
    steps: list[str] = []
    be_log_f = open(E2E_DIR / "backend.log", "w", encoding="utf-8")
    fe_log_f = open(E2E_DIR / "frontend.log", "w", encoding="utf-8")

    try:
        # 0. Build frontend (production bundle served by `vite preview`)
        if not skip_build:
            npm_bin = shutil.which("npm") or "npm.cmd"
            b = subprocess.run(
                [npm_bin, "run", "build"], cwd=str(FRONTEND_DIR),
                capture_output=True, text=True, timeout=180,
            )
            if b.returncode != 0:
                raise RuntimeError(f"Frontend build failed:\n{b.stdout}\n{b.stderr}")
        steps.append("frontend_build_ok")

        # Start isolated backend & frontend servers
        be_env = dict(os.environ)
        be_env.update({
            "DATABASE_URL": e2e_db_url,
            "APP_DEBUG": "false",
            "OCR_PROVIDER": "glm_ocr",
            "PYTHONUNBUFFERED": "1",
        })
        be_proc = subprocess.Popen(
            [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(be_port)],
            cwd=str(BACKEND_DIR), env=be_env, stdout=be_log_f, stderr=subprocess.STDOUT,
        )
        _wait_http_ok(f"http://127.0.0.1:{be_port}/health", timeout_s=60)

        node_bin = shutil.which("node") or "node.exe"
        fe_env = dict(os.environ)
        fe_env["VITE_API_PROXY_TARGET"] = f"http://127.0.0.1:{be_port}"
        fe_proc = subprocess.Popen(
            [node_bin, str(FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"), "preview",
             "--host", "127.0.0.1", "--port", str(fe_port), "--strictPort"],
            cwd=str(FRONTEND_DIR), env=fe_env, stdout=fe_log_f, stderr=subprocess.STDOUT,
        )
        _wait_http_ok(web_base, timeout_s=60)
        steps.append("servers_up_isolated_db")

        seed_info = _seed_via_api(api_base)
        headers = seed_info["headers"]
        pdf_path = E2E_DIR / f"{INV_NO}.pdf"
        _write_test_pdf(pdf_path)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.set_default_timeout(45000)
            page_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            try:
                # 1. Login through real UI
                page.goto(web_base, wait_until="domcontentloaded")
                page.locator('input[type="email"]').fill(E2E_EMAIL)
                page.locator('input[type="password"]').fill(E2E_PASSWORD)
                page.get_by_role("button", name="Sign In").click()
                page.get_by_role("heading", name="Dashboard").wait_for()
                steps.append("login_ok")

                # 2. Upload invoice PDF via batch upload UI & watch background job complete
                page.locator("nav").get_by_role("button", name="Invoices", exact=True).click()
                page.get_by_role("heading", name="Invoices", exact=True).wait_for()
                page.locator('input[type="file"]').set_input_files(str(pdf_path))
                page.get_by_role("button", name="Upload & Process 1 Invoice(s)").click()
                page.get_by_text("Batch complete: 1 processed").wait_for(timeout=90000)

                inv_row = page.locator("tbody tr").filter(has_text=INV_NO)
                inv_row.first.wait_for()
                row_text = inv_row.first.inner_text()
                assert "RM 1,200.00" in row_text, f"Expected extracted total RM 1,200.00 in row, got: {row_text}"
                assert "exception" in row_text.lower(), f"Expected price variance to produce exception status, got: {row_text}"
                assert "approved" not in row_text.lower(), "Invoice must never be auto-approved!"
                steps.append("upload_and_auto_match_exception_ok")

                # Payment must be blocked while in exception (control check via API)
                with httpx.Client(timeout=15.0) as client:
                    inv_list = client.get(f"{api_base}/invoices", headers=headers).json()
                    inv_id = next(i["id"] for i in inv_list if i["invoice_number"] == INV_NO)
                    r_pay_block = client.post(f"{api_base}/payments?invoice_id={inv_id}&amount=1200", json={}, headers=headers)
                    assert r_pay_block.status_code == 400, "Payment must be blocked before approval/exception resolution!"

                # 3. Review screen: document image loads, click field highlights source bbox, confirm
                inv_row.first.get_by_role("button", name="Review", exact=True).click()
                page.get_by_text("Document — Source Region Highlight").wait_for()
                img = page.locator('img[alt="Invoice page"]')
                img.wait_for()
                assert img.evaluate("(el) => el.complete && el.naturalWidth > 0"), "Document preview image failed to load"

                import re
                page.locator("div.font-medium").filter(has_text=re.compile(r"^total$")).first.click()
                page.get_by_text("Source text:").wait_for()
                src_text = page.get_by_text("Source text:").inner_text()
                assert "1200" in src_text.replace(",", ""), f"Highlight source text did not match total field: {src_text}"
                assert page.locator("div.border-red-500").count() >= 1, "Bbox highlight overlay box not rendered"

                page.get_by_role("button", name="Accept All Review Fields").click()
                page.get_by_text("Confirmed", exact=False).first.wait_for()
                with httpx.Client(timeout=15.0) as client:
                    detail = client.get(f"{api_base}/invoices/{inv_id}", headers=headers).json()
                    assert detail["status"] not in ("approved", "paid"), "Review must never auto-approve an invoice!"
                    assert len(detail["fields"]) > 0, "Review screen fields must be persisted"
                steps.append("review_bbox_highlight_and_confirm_ok")

                # 4. Match explicitly via UI button (re-match must succeed cleanly, no UNIQUE crash)
                page.locator("nav").get_by_role("button", name="Invoices", exact=True).click()
                inv_row = page.locator("tbody tr").filter(has_text=INV_NO)
                inv_row.first.wait_for()
                inv_row.first.get_by_role("button", name="Match", exact=True).click()
                page.get_by_text("Match found discrepancies").wait_for()
                steps.append("match_to_exception_ok")

                # 5. Exception screen: verify open price-mismatch exception & resolve via human Approve
                inv_row.first.get_by_role("button", name="Exceptions", exact=True).click()
                page.get_by_role("heading", name="Exceptions").wait_for()
                ex_row = page.locator("tbody tr").filter(has_text=INV_NO).first
                ex_row.wait_for()
                ex_text = ex_row.inner_text()
                assert "price mismatch" in ex_text.lower(), f"Expected price mismatch exception, got: {ex_text}"
                assert "open" in ex_text.lower()
                ex_row.get_by_role("button", name="Approve", exact=True).click()
                page.get_by_text("Exception action 'approve' recorded.").wait_for()
                steps.append("exception_approve_action_ok")

                # 6. Approve (if still awaiting approval / exception on invoice row) and Pay in 1-2 clicks
                page.locator("nav").get_by_role("button", name="Invoices", exact=True).click()
                inv_row = page.locator("tbody tr").filter(has_text=INV_NO)
                inv_row.first.wait_for()
                if "approved" not in inv_row.first.inner_text().lower():
                    inv_row.first.get_by_role("button", name="Approve", exact=True).click()
                    inv_row2 = page.locator("tbody tr").filter(has_text=INV_NO).first
                    inv_row2.get_by_role("button", name="Pay", exact=True).wait_for()

                inv_row_pay = page.locator("tbody tr").filter(has_text=INV_NO).first
                inv_row_pay.get_by_role("button", name="Pay", exact=True).wait_for()
                inv_row_pay.locator('input[type="number"]').fill("1200")
                inv_row_pay.get_by_role("button", name="Pay", exact=True).click()
                page.get_by_text("Recorded payment of RM 1200").wait_for()

                inv_row_paid = page.locator("tbody tr").filter(has_text=INV_NO).first
                inv_row_paid.get_by_text("paid", exact=True).wait_for()
                steps.append("approve_and_pay_ui_ok")

                # 7. API verification of final state
                with httpx.Client(timeout=15.0) as client:
                    detail = client.get(f"{api_base}/invoices/{inv_id}", headers=headers).json()
                    assert detail["status"] == "paid", f"Final invoice status expected 'paid', got {detail['status']}"
                    assert isinstance(detail["total"], str), "Invoice total must be serialized as string"
                    payments = client.get(f"{api_base}/payments?invoice_id={inv_id}", headers=headers).json()
                    assert len(payments) == 1 and payments[0]["status"] == "paid"
                    assert float(payments[0]["amount"]) == 1200.0
                    assert isinstance(payments[0]["amount"], str)
                    open_excs = client.get(f"{api_base}/exceptions?status=open", headers=headers).json()
                    assert not [e for e in open_excs if e["invoice_id"] == inv_id], "Open exceptions still remain on paid invoice"

                assert not page_errors, f"Uncaught browser JS errors during journey: {page_errors}"
                steps.append("api_final_state_and_zero_js_errors_verified")

            except Exception:
                page.screenshot(path=str(E2E_DIR / "e2e_failure.png"), full_page=True)
                raise
            finally:
                context.close()
                browser.close()

        return {
            "status": "PASSED",
            "steps": steps,
            "invoice_number": INV_NO,
            "final_status": "paid",
            "payment_amount": "1200.00",
            "isolated_db": str(db_file),
        }
    except Exception as e:
        be_log = (E2E_DIR / "backend.log").read_text(encoding="utf-8", errors="ignore")[-3000:] if (E2E_DIR / "backend.log").exists() else ""
        fe_log = (E2E_DIR / "frontend.log").read_text(encoding="utf-8", errors="ignore")[-1500:] if (E2E_DIR / "frontend.log").exists() else ""
        traceback.print_exc()
        print("--- BACKEND LOG TAIL ---\n", be_log)
        print("--- FRONTEND LOG TAIL ---\n", fe_log)
        raise
    finally:
        _terminate_proc(fe_proc)
        _terminate_proc(be_proc)
        be_log_f.close()
        fe_log_f.close()


@pytest.mark.skipif(os.environ.get("RUN_E2E") != "1", reason="E2E browser test runs when RUN_E2E=1 (or run file directly)")
def test_main_journey_playwright():
    res = run_journey()
    assert res["status"] == "PASSED"
    assert res["final_status"] == "paid"


if __name__ == "__main__":
    skip_build = "--skip-build" in sys.argv
    result = run_journey(skip_build=skip_build)
    print("E2E JOURNEY PASSED:")
    print(json.dumps(result, indent=2))
