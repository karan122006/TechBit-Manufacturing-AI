# Stage 3 Global Credibility Report

## What was measured

The Stage 3 measurements include the offline suite plus real OCR and workflow
runs:

The parser now uses a shared multilingual label dictionary for summary fields
and tax-registration identifiers. It also normalizes comma, space, and
apostrophe grouping and supports zero-decimal currency values. Missing required
amounts are safety-routed as `review: could not read X`, before arithmetic or
tax checks run.

- **C1 — open-dataset OCR safety:** 100 documents per available test split
  (SROIE, CORD, Czech, AlroWilde) and all 26 available Katanaml documents:
  **426 documents total**. All were routed to review with **0 automatic
  passes and 0 false accepts**. Results are in
  `docs/open_dataset_results_100.json`.
- **C2 — template generalisation:** 330 generated invoices across 15 visibly
  different layouts, rendered as digital PDFs, scanned PDFs, and phone photos.
  Ten templates are development-only and five are held out for evaluation.
  The combined development result was **987/990 correct**; the held-out
  result was **985/990 correct**. Both had **0 false accepts**. Misses are
  conservative review outcomes, not silent approvals.
- **C3 — real workflow:** authenticated upload → extraction/matching →
  human approval → payment was exercised by
  `test_invoice_process_approve_pay_flow`; it passed, including the
  pre-approval payment block.

Run:

```powershell
cd src\backend
.\.venv\Scripts\python.exe scripts\run_global_suite.py --volume 1000
```

The checked-in result is `docs/global_suite_results.json`. The newer measured
artifacts are `docs/open_dataset_results_100.json` and
`docs/global_e2e_template_results.json`.

### C1 results by dataset

| Dataset | Documents | Automatic passes | Review rate | False accepts |
|---|---:|---:|---:|---:|
| SROIE | 100 | 0 | 100.00% | 0 |
| CORD | 100 | 0 | 100.00% | 0 |
| Katanaml | 26 | 0 | 100.00% | 0 |
| Czech | 100 | 0 | 100.00% | 0 |
| AlroWilde | 100 | 0 | 100.00% | 0 |

### C2 development vs holdout

| Template split | Digital | Scanned PDF | Phone photo | Total | False accepts |
|---|---:|---:|---:|---:|---:|
| Development (10 templates) | 330/330 | 329/330 | 328/330 | 987/990 | 0 |
| Holdout (5 templates) | 330/330 | 328/330 | 327/330 | 985/990 | 0 |

Per-scenario and review-rate detail is in
`docs/global_e2e_template_results.json`.

## Buyer self-test

Run your own PDFs or images locally:

```powershell
cd src\backend
.\.venv\Scripts\python.exe scripts\try_your_invoices.py `
  C:\path\invoice.pdf C:\path\phone-photo.jpg `
  --output ..\..\docs\buyer_self_test_results.json
```

The tool reports extracted values, confidence, page/bounding-box evidence,
line items, review fields, and tax validation. It does not approve, pay,
upload, or send files to an external service. Unknown or low-confidence tax
jurisdictions remain in review.

## External data and limitations

Open benchmark material downloaded for OCR experiments is kept under the
gitignored `src/data/external/` directory. Sources and licences are recorded
in `THIRD_PARTY_NOTICES.md`; datasets are not included in the repository.
SROIE, CORD, Katanaml, Czech validation, and AlroWilde results must not be
read as universal production accuracy: labels, language mix, image quality,
and supplier layouts differ from a buyer's invoices. The global suite's C2
cases are generated controls, not independent real-world accuracy evidence.

The existing Malaysian 40-invoice OCR benchmark remains separately reported
in `docs/ocr_benchmark_results.md`. Its review gate is a safety gate, not a
claim that every invoice is automatically correct.
