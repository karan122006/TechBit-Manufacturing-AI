# Stage 3 Global Credibility Report

## What was measured

`src/backend/scripts/run_global_suite.py` is an offline, deterministic suite:

- **C1 — pack coverage:** all 22 jurisdiction packs, required fields, rates,
  and official source records.
- **C2 — validation correctness:** 330 generated cases (66 each for clean,
  wrong-tax, line-arithmetic, total-arithmetic, and unknown-jurisdiction
  scenarios). Unknown jurisdictions must return `review`, never a wrong-tax
  failure or silent pass.
- **C3 — volume/capture contract:** a configurable deterministic simulation
  measuring field/line-cell capture and throughput. It excludes OCR and disk
  I/O, so it is not an end-to-end OCR throughput claim.

Run:

```powershell
cd src\backend
.\.venv\Scripts\python.exe scripts\run_global_suite.py --volume 1000
```

The checked-in result is `docs/global_suite_results.json`. It records the
execution date, case-level verdicts, elapsed time, and measurement scope.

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
