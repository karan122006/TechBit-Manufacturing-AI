"""Playwright UI verification (Stage 2 Task 6):
  - Review and Exceptions screens clearly display reasons for new supplier exceptions (impersonation lookalike).
  - Browser Logout revokes the token's jti server-side (subsequent API call with old token gets 401).

Run directly:
    python tests/e2e/test_supplier_controls_ui.py
Or via pytest with RUN_E2E=1.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_main_journey as base_e2e  # reuse _free_port, _wait_http_ok, _terminate_proc helpers

E2E_DIR = base_e2e.PROJECT_ROOT / ".e2e_ui_tmp"
UI_EMAIL = "ui_admin@techbit.example"
UI_PASS = "ui-pass-1234"


def run_ui_journey(skip_build: bool = False) -> dict:
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(base_e2e.BROWSERS_PATH)
    from playwright.sync_api import sync_playwright

    if E2E_DIR.exists():
        shutil.rmtree(E2E_DIR, ignore_errors=True)
    E2E_DIR.mkdir(parents=True, exist_ok=True)

    be_port, fe_port = base_e2e._free_port(), base_e2e._free_port()
    db_file = E2E_DIR / "ui.db"
    be_env = dict(os.environ)
    be_env.update({
        "DATABASE_URL": f"sqlite:///{db_file.as_posix()}",
        "APP_DEBUG": "false",
        "PYTHONUNBUFFERED": "1",
    })

    be_log = open(E2E_DIR / "be.log", "w", encoding="utf-8")
    fe_log = open(E2E_DIR / "fe.log", "w", encoding="utf-8")
    be_proc = fe_proc = None

    try:
        if not skip_build:
            npm_bin = shutil.which("npm") or "npm.cmd"
            b = subprocess.run([npm_bin, "run", "build"], cwd=str(base_e2e.FRONTEND_DIR), capture_output=True, text=True, timeout=180)
            assert b.returncode == 0, f"Frontend build failed: {b.stderr}"

        be_proc = subprocess.Popen(
            [str(base_e2e.VENV_PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(be_port)],
            cwd=str(base_e2e.BACKEND_DIR), env=be_env, stdout=be_log, stderr=subprocess.STDOUT,
        )
        base_e2e._wait_http_ok(f"http://127.0.0.1:{be_port}/health", timeout_s=60)

        node_bin = shutil.which("node") or "node.exe"
        fe_env = dict(os.environ)
        fe_env["VITE_API_PROXY_TARGET"] = f"http://127.0.0.1:{be_port}"
        fe_proc = subprocess.Popen(
            [node_bin, str(base_e2e.FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"), "preview",
             "--host", "127.0.0.1", "--port", str(fe_port), "--strictPort"],
            cwd=str(base_e2e.FRONTEND_DIR), env=fe_env, stdout=fe_log, stderr=subprocess.STDOUT,
        )
        api_base = f"http://127.0.0.1:{be_port}/api/v1"
        web_base = f"http://127.0.0.1:{fe_port}"
        base_e2e._wait_http_ok(web_base, timeout_s=60)

        # Seed supplier Sinar + PO via API; upload Syner PDF via API and run extract+process
        from reportlab.pdfgen import canvas
        with httpx.Client(timeout=30.0) as client:
            client.post(f"{api_base}/auth/register", json={"email": UI_EMAIL, "full_name": "UI Admin", "password": UI_PASS, "role": "admin"})
            tok = client.post(f"{api_base}/auth/login", json={"email": UI_EMAIL, "password": UI_PASS}).json()["access_token"]
            h = {"Authorization": f"Bearer {tok}"}
            client.post(f"{api_base}/orgs/", json={"slug": "ui-org", "name": "UI Test Org"}, headers=h)
            r = client.post(f"{api_base}/suppliers/", json={
                "display_name": "Sinar Elektronik Sdn Bhd", "sst_number": "W10-1808-10000002",
            }, headers=h)
            sup_id = r.json()["id"]
            r = client.post(f"{api_base}/purchase-orders/", json={
                "supplier_id": sup_id, "po_number": "PO-UI-SINAR-1", "ordered_at": "2026-12-01",
                "total_amount": 17700, "payment_terms": "Net 30",
                "lines": [{"line_no": 1, "description": "Ball Bearing 6204-2RS", "qty_ordered": 1200, "uom": "pieces", "unit_price": 14.75, "amount": 17700}],
            }, headers=h)
            po_id = r.json()["id"]

            pdf_path = E2E_DIR / "syner_ui.pdf"
            c = canvas.Canvas(str(pdf_path))
            for y, ln in [
                (790, "Syner Elektronik Sdn Bhd"), (770, "TAX INVOICE"),
                (750, "SST No: W10-1808-10000002"), (730, "Invoice No: INV-UI-SYNER-1"),
                (710, "Date: 2026-12-23"), (695, "Due Date: 2027-01-22"), (680, "PO No: PO-UI-SINAR-1"),
                (650, "Description Qty UOM Unit Price Amount"),
                (630, "Ball Bearing 6204-2RS 1200 pieces 14.75 17700.00"),
                (610, "Subtotal: RM 17700.00"), (590, "Total: RM 17700.00"),
            ]:
                c.setFont("Helvetica", 10)
                c.drawString(40, y, ln)
            c.save()
            r_up = client.post(f"{api_base}/documents/upload", files={"file": ("syner_ui.pdf", pdf_path.read_bytes(), "application/pdf")}, headers=h)
            doc_id = r_up.json()["id"]
            r_ex = client.post(f"{api_base}/documents/{doc_id}/extract", headers=h)
            assert r_ex.status_code == 200, r_ex.text
            inv_id = r_ex.json()["id"]
            r_pr = client.post(f"{api_base}/invoices/{inv_id}/process", json={}, headers=h)
            assert r_pr.status_code == 200, r_pr.text
            inv_state = client.get(f"{api_base}/invoices/{inv_id}", headers=h).json()
            assert inv_state["status"] == "exception", f"Expected Syner in exception, got {inv_state['status']}"

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.set_default_timeout(30000)
            try:
                # Login via UI
                page.goto(web_base, wait_until="domcontentloaded")
                page.locator('input[type="email"]').fill(UI_EMAIL)
                page.locator('input[type="password"]').fill(UI_PASS)
                page.get_by_role("button", name="Sign In").click()
                page.get_by_role("heading", name="Dashboard").wait_for()
                browser_token = page.evaluate("() => localStorage.getItem('techbit_token')")
                assert browser_token

                # Review screen shows reason for unknown_supplier (impersonation)
                page.locator("nav").get_by_role("button", name="Invoices", exact=True).click()
                row = page.locator("tbody tr").filter(has_text="INV-UI-SYNER-1")
                row.first.wait_for()
                row.first.get_by_role("button", name="Review", exact=True).click()

                panel = page.locator('[data-testid="review-exceptions-panel"]')
                panel.wait_for()
                panel.get_by_text("possible impersonation").first.wait_for()
                panel_text = panel.inner_text()
                assert "impersonation" in panel_text and "Sinar Elektronik Sdn Bhd" in panel_text
                assert "controller" in panel_text.lower()

                # Click Open Exceptions Screen -> Exceptions screen shows reason + role
                panel.get_by_role("button", name="Open Exceptions Screen").click()
                page.get_by_role("heading", name="Exceptions", exact=True).wait_for()
                ex_row = page.locator("tbody tr").filter(has_text="impersonation").first
                ex_row.wait_for()
                ex_row_text = ex_row.inner_text()
                assert "impersonation" in ex_row_text and "controller" in ex_row_text.lower()

                # Logout via UI -> token revoked server-side
                page.get_by_role("button", name="Logout").click()
                page.get_by_role("button", name="Sign In").wait_for()
                with httpx.Client(timeout=10.0) as client:
                    me = client.get(f"{api_base}/auth/me", headers={"Authorization": f"Bearer {browser_token}"})
                    assert me.status_code == 401, f"Logged-out browser token still accepted: {me.status_code}"
            except Exception:
                page.screenshot(path=str(E2E_DIR / "ui_failure.png"), full_page=True)
                raise
            finally:
                context.close()
                browser.close()

        return {
            "status": "PASSED",
            "review_shows_reason": True,
            "exceptions_shows_reason_and_role": True,
            "logout_token_revoked_status": 401,
        }
    finally:
        base_e2e._terminate_proc(fe_proc)
        base_e2e._terminate_proc(be_proc)
        be_log.close()
        fe_log.close()


@pytest.mark.skipif(os.environ.get("RUN_E2E") != "1", reason="UI E2E runs when RUN_E2E=1 (or run file directly)")
def test_supplier_controls_ui():
    assert run_ui_journey()["status"] == "PASSED"


if __name__ == "__main__":
    import json
    print("UI E2E PASSED:", json.dumps(run_ui_journey(skip_build="--skip-build" in sys.argv), indent=2))
