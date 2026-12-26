# Eunomic — Finance Operations Platform

A lean, local Malaysian SME manufacturing finance prototype. **Deterministic rules handle all money, matching, duplicate detection, and approvals.** OCR and small local LLMs only *propose* values on invoices — nothing is ever auto-approved or paid without a human click.

## One-Click Demo (`start_app.bat`)

Double-click **`start_app.bat`** in this folder. It:
1. Runs safe, additive SQLite migrations + idempotent seed (never wipes `techbit.db`).
2. Creates the rich demo dataset on first run (skips on later runs).
3. Starts FastAPI on `http://127.0.0.1:8000` and React/Vite on `http://127.0.0.1:3000` and opens the browser.

| Login | Email | Password | What's inside |
|---|---|---|---|
| **Full Demo Org** (recommended) | `demo@perdana.com` | `demo123` | Perdana Auto Components Sdn Bhd — 20 suppliers, 30 POs over 3 months, GRNs & quality inspections, 19 invoices (5 paid, 5 approved, 4 awaiting approval, 5 exceptions incl. price increases, short deliveries, a duplicate, plus a real OCR-processed scanned invoice) |
| Base Org | `admin@precisionauto.com` | `admin123` | Clean slate org with 1 supplier, ready for manual entry |

Manual startup (if not using `start_app.bat`):

```powershell
# Terminal 1 — Backend (Windows PowerShell)
cd src\backend
.\.venv\Scripts\Activate.ps1
python -m app.seed
python -m app.demo_data
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Frontend
cd src\frontend
npm run dev
```

---

## Demo in 5 minutes

Prerequisite: run `start_app.bat` (or manual commands above) and open `http://127.0.0.1:3000`. For scans/photos, GLM-OCR (`glm-ocr:q8_0` via local Ollama) is the default — if Ollama is not running, extraction automatically continues with RapidOCR (PP-OCRv5 English mobile on CPU).

### 0:00 – 0:45 · Dashboard KPIs that click through
1. Sign in as `demo@perdana.com` / `demo123`.
2. On **Dashboard**, review Total Accounts Payable, Overdue Payments, Due in Next 7 / 30 Days, Open Exceptions, Amount at Risk, Awaiting Approval, and Approved to Pay.
3. Click **Open Exceptions** (or **Overdue Payments**) — you land on the matching filtered Invoices / Exceptions list, not a dead card.

### 0:45 – 2:00 · Upload & Review (evidence + low-confidence queue)
1. Click **Invoices** in the left sidebar. Notice the pre-loaded `SCAN-...` invoice (processed by real OCR from an image-only PDF).
2. Drag & drop a supplier invoice PDF (or `.png`/`.jpg` photo) into the upload box — or click it to browse — then click **Upload & Process N Invoice(s)**. You can drop up to 50 files at once; watch the live batch progress bar and per-file status.
3. Click **Review** on any invoice row:
   - Left: rendered page image (via `pypdfium2`). Right: extracted fields.
   - Click any field (e.g. `total`) → red bounding-box overlay highlights where that value came from on the document, with source text underneath.
   - Low-confidence fields are highlighted amber with `NEEDS REVIEW`.
   - Keyboard shortcuts: `↑`/`↓` (or `j`/`k`) move between fields, `Enter` confirms and jumps to the next field needing review, `Alt+Enter` inside the input box saves & moves next, or click **Accept All Review Fields**.
   - Confirming a field sets its value as human-verified (`source='human'`, `confidence=1.0`) and teaches supplier label memory for that supplier's next invoice.

### 2:00 – 3:30 · Auto-link PO → 3-way match → Exception or Ready for Approval
1. Go back to **Invoices** (click **Invoices** in sidebar).
2. Use the filter pills (`All Invoices`, `With Exceptions`, `Awaiting Approval`, `Approved to Pay`) to explore pre-built scenarios:
   - **Price increase** invoices (`price_mismatch`) — supplier billed above PO unit price.
   - **Short delivery** invoices (`qty_mismatch`) — billed 100% of PO when only 70% was received/accepted at GRN.
   - **Duplicate invoice** — same supplier and invoice number as an already-paid invoice (`duplicate_invoice`, hard-blocked from payment).
3. On any `exception` or `received` row, click **Match** (1 click) — runs deterministic 3-way/4-way matching against PO + GRN + quality inspection + UOM. Clean matches go to `awaiting_approval` (never `approved`). Discrepancies create open exceptions and put the invoice in `exception`.

### 3:30 – 4:30 · Human Approve → Pay
1. Click **Exceptions** on an exception invoice row (or **Exceptions** in sidebar).
2. Read **Amount at Risk** and the reason. Click **Approve** to release/accept it as a human decision (role limits enforced: clerk/viewer cannot approve; manager limit RM 5,000; admin/controller unlimited; segregation-of-duties enforced). Other still-open exceptions on the same invoice keep blocking approval/payment until resolved.
3. Click **Invoices** in the sidebar — the invoice is now `approved` (if all open exceptions are resolved) or can be approved with the row **Approve** button once exceptions are resolved.
4. On an `approved` row, leave the payment box blank (defaults to remaining balance) or type an amount, and click **Pay**. Status changes to `paid` (or `partially_paid` for partial payments). Payments are **tracking records only — no bank transfer**.

### 4:30 – 5:00 · Excel / CSV Imports (Suppliers, POs, GRNs)
1. Click **Integrations** in the sidebar.
2. Import Suppliers, Purchase Orders, and Goods Receipts from CSV/Excel — restricted to `admin` or `controller` roles.

---

## Hosting (several companies on one server)

Everything runs in Docker: PostgreSQL, the API (applies database migrations on start), a background
worker that reads uploaded invoices, and the web app.

```bash
cp .env.production.example .env.production     # set POSTGRES_PASSWORD, SECRET_KEY, PUBLIC_APP_URL
docker compose --env-file .env.production up -d --build
```

Put an HTTPS proxy (Caddy, a cloud load balancer) in front of port 8080. The API refuses to start in
production with the placeholder secret, with SQLite, or with debug on.

| Task | How |
|---|---|
| New customer | They sign up on the sign-in page ("Create a company account") and get a 14-day trial |
| Invite colleagues | Team page; the link is emailed when `SMTP_HOST` is set, and always shown to copy |
| Eunomic staff account | `docker compose exec api python -m app.platform_admin you@eunomic.my` |
| Record a subscription payment | `POST /api/v1/platform/companies/{id}/payments` with `months` and `reference` (staff only) |
| MyInvois | Set `MYINVOIS_CLIENT_ID/SECRET` (Eunomic's intermediary credentials); each company adds its TIN on the Team page |
| Change the database schema | Change the model, then `alembic revision --autogenerate -m "..."` in `src/backend`; read the file before committing |
| Brand files | Logo, symbol, favicon and app icons in `src/frontend/public/brand` (from the Eunomic logo pack); colours in `src/frontend/tailwind.config.js` |
| Backups | The database's own backups (managed PostgreSQL or `pg_dump`) and the `uploads` volume |

Tests run on SQLite by default; `TECHBIT_TEST_PG=postgresql+psycopg://user@host/db` runs the same
suite on PostgreSQL. CI runs both.

## How Invoice Reading Works (Step 2)

- **Digital PDFs** (have an embedded text layer): read with `pypdfium2` + `pdfplumber` — **no OCR called** (~0.03–0.06 s/invoice).
- **Scans / phone photos / image-only PDFs**:
  - **RapidOCR 3.x** (`rapidocr`) with **PP-OCRv5 English mobile ONNX models** (`ch_PP-OCRv5_det_mobile.onnx` + `en_PP-OCRv5_rec_mobile.onnx`, Apache-2.0) on ONNX Runtime CPU, 4 threads, `limit_type=max` at 960px. Provides text, measured OCR scores, and bounding boxes; row grouping is tilt-aware for angled phone photos.
  - **GLM-OCR 0.9B** (`glm-ocr:q8_0`, MIT weights) via local Ollama on GPU supplements hard string codes (`invoice_number`, `myinvois_uid`) or fills missing fields depending on `OCR_PROVIDER` (**`hybrid` default** — RapidOCR layout + GLM-OCR on photos/missing fields, benchmarked at 0 false accepts with Stage 2 review gate; also `glm_ocr` or `rapidocr`).
  - **Deterministic field & line parser** first (`field_parser.py`). A small local LLM (`qwen2.5:1.5b` via Ollama, structured JSON) is called **only** for missing fields when `use_llm_fallback=True`.
  - **Grounding gate**: every value must literally appear in the document's extracted text — LLM hallucinations are rejected (`value_appears_in_text`).
  - **Confidence**: `0.5 × OCR score + 0.5 × (rule checks passed / checks total)` — never invented. Fields below the review floor (`0.75`) are marked `pending_review` and route the invoice to `extraction_review`, which blocks matching until a human reviews them.
  - **Supplier memory**: human corrections learn unusual supplier labels into `SupplierLayoutMemory` and are applied to that supplier's future invoices.

## Configuration (`src/backend/.env`)

See `src/backend/.env.example`:
- `OCR_PROVIDER=hybrid` (`hybrid` default — benchmarked 0 false accepts on 40-invoice gate benchmark; also `glm_ocr` or `rapidocr`)
- `OLLAMA_URL=http://127.0.0.1:11434`
- `GLM_OCR_MODEL=glm-ocr:q8_0` (MIT)
- `OLLAMA_MODEL=qwen2.5:1.5b` (Apache-2.0, used only for missing-field JSON fallback)
- Ollama models required for full default stack: `ollama pull glm-ocr:q8_0` and `ollama pull qwen2.5:1.5b`. RapidOCR models download automatically inside the local `.venv` on first use.

## Architecture & Licences

- **Backend**: Python 3.11+, FastAPI, SQLAlchemy, SQLite (`src/backend/techbit.db`). Background batch jobs run via FastAPI `BackgroundTasks` + SQLite `batch_jobs` table — no Postgres, Redis, Celery, or Docker.
- **Frontend**: React + Vite + TypeScript + Tailwind CSS (`src/frontend/`).
- **Money**: pure `Decimal` in logic; API money fields serialized as strings (`Decimal` in Pydantic schemas).
- **Migrations**: additive-only (`run_safe_migrations()` adds missing columns and upgrades legacy `BIGINT` audit PK to SQLite `INTEGER PRIMARY KEY` while preserving every audit row and hash verbatim).
- **Licences**: MIT / BSD / Apache-2.0 only for OCR/models/app libraries. **No PyMuPDF/fitz (AGPL), no GPL/AGPL code, no MinerU, no non-commercial models.** Full verification and disclosures (including `certifi` MPL-2.0 CA-bundle and test-only Playwright browser components) are in **`THIRD_PARTY_NOTICES.md`**.

## Running Tests & Verification

```powershell
cd src\backend
.\.venv\Scripts\Activate.ps1

# 1. Unit & integration test suite (includes benchmark pipeline rules, Step 1/3/4 tests, migrations; E2E skipped by default)
python -m pytest tests/ -q --basetemp="C:\Users\karan\Desktop\TechBit-Manufacturing-AI\.pytest_tmp"

# 2. Vertical slice script check (isolated temp DB inside workspace)
python verify_vertical_slice.py

# 3. Playwright browser E2E (upload -> review -> match -> exception -> approve -> pay on isolated DB/ports)
#    First-time setup (keeps Chromium inside this workspace):
$env:PLAYWRIGHT_BROWSERS_PATH = "C:\Users\karan\Desktop\TechBit-Manufacturing-AI\.playwright-browsers"
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python tests/e2e/test_main_journey.py
# (or run via pytest: $env:RUN_E2E = "1"; python -m pytest tests/e2e/test_main_journey.py -v)

# 4. Reproduce the OCR benchmark on the 40-invoice corpus (16 digital PDF, 12 scanned PDF, 12 phone photos)
python scripts/run_ocr_benchmark.py --options rapidocr_det,glm_ocr_det,hybrid_det,hybrid_llm05,hybrid_llm15,llm_primary_05,llm_primary_15
# Corpus generator (regenerates labelled synthetic Malaysian invoices deterministically):
python scripts/generate_eval_corpus.py

# 5. Reproduce the Stage 3 global suite (22 packs, 330 generated tax cases,
#    and deterministic capture/volume telemetry; no external data required)
python scripts/run_global_suite.py --volume 1000

# 6. Run buyer self-test locally; reports evidence and review status only
python scripts/try_your_invoices.py C:\path\invoice.pdf --output ..\..\docs\buyer_self_test_results.json
```

## Project Structure

```
TechBit-Manufacturing-AI/
├── THIRD_PARTY_NOTICES.md          # Licence records for all libraries & models
├── start_app.bat                   # One-click launcher (migrations, idempotent seeds, backend + frontend)
├── README.md
├── docs/                           # Documentation & benchmark summary
├── src/
│   ├── data/
│   │   ├── eval_corpus/            # 40 labelled Malaysian invoices + labels.json
│   │   └── ocr_benchmark_results.json  # Raw measured benchmark results
│   ├── backend/
│   │   ├── app/
│   │   │   ├── models/             # SQLAlchemy models (incl. BatchJob, SupplierLayoutMemory)
│   │   │   ├── schemas/            # Pydantic schemas (Decimal money)
│   │   │   ├── services/           # Extraction pipeline, deterministic matching, tax, payments, audit
│   │   │   ├── api/                # FastAPI routers
│   │   │   ├── demo_data.py        # 3-month Malaysian demo dataset generator (separate org)
│   │   │   ├── seed.py             # Idempotent base seed
│   │   │   └── main.py             # FastAPI app entry point
│   │   ├── scripts/                # Benchmark, global suite & self-test scripts
│   │   ├── tests/                  # pytest suite (plus tests/e2e Playwright test)
│   │   └── verify_vertical_slice.py
│   └── frontend/                   # React + Vite + Tailwind UI
└── .playwright-browsers/           # Workspace-local Chromium for Playwright E2E tests
```

Stage 3 measured scope and limitations are documented in
`docs/credibility_report.md`; generated results are in
`docs/global_suite_results.json`.
