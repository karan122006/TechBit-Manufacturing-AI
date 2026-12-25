# Stage 3 Global Credibility Report

## What was measured

The Stage 3 measurements include the offline suite plus real OCR and workflow
runs:

- **C1 — open-dataset OCR safety:** five documents each from SROIE, CORD,
  Katanaml, Czech, and AlroWilde, processed through RapidOCR and the real
  extraction gate. All 25 sampled documents went to review with **0 false
  accepts**. Per-dataset results are in
  `docs/open_dataset_results.json`; this is a safety measurement, not a
  universal OCR accuracy claim.
- **C2 — global end-to-end validation:** 330 generated invoices rendered as
  digital PDFs, scanned PDFs, and phone photos (**990 renders**). The result
  was **988/990 correct with 0 false accepts** and an overall review rate of
  **11.41%**. The two misses were conservative review outcomes: one scanned
  multi-page render and one phone-photo withholding render. Results by
  scenario are in `docs/global_e2e_results.json`.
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
artifacts are `docs/open_dataset_results.json` and
`docs/global_e2e_results.json`.

### C2 results by scenario

| Scenario | Renders | Correct | False accepts | Review rate |
|---|---:|---:|---:|---:|
| clean | 66 | 66 | 0 | 0.00% |
| wrong_tax | 66 | 66 | 0 | 0.00% |
| multi_rate | 66 | 66 | 0 | 0.00% |
| inclusive | 66 | 66 | 0 | 0.00% |
| split | 66 | 66 | 0 | 0.00% |
| compound | 66 | 66 | 0 | 0.00% |
| withholding | 66 | 65 | 0 | 1.52% |
| credit_note | 66 | 66 | 0 | 0.00% |
| fx | 66 | 66 | 0 | 0.00% |
| multi_page | 66 | 65 | 0 | 1.52% |
| non_latin | 66 | 66 | 0 | 0.00% |
| arithmetic_mismatch | 66 | 66 | 0 | 0.00% |
| currency_mismatch | 66 | 66 | 0 | 68.18% |
| reverse_charge | 66 | 66 | 0 | 0.00% |
| unknown | 66 | 66 | 0 | 100.00% |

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
