# TechBit OCR & Invoice Extraction Benchmark — Measured Results

> **Stage 2 Task 3 update (branch `stage-2-controls`) — hybrid gate before vs after (40 invoices, same code base otherwise):**
> - **Before gate fix** (`src/data/ocr_benchmark_before_stage2.json`, `hybrid_det`): false accepts **2** (2 wrong `myinvois_uid` passed confidence gate); sent to review **0/40 (0.0%)**; mean **3.944 s**/invoice (median 5.100 s; by kind mean: digital 0.053 s, scan 5.589 s, photo 7.488 s).
> - **After gate fix** (final code on branch `stage-2-controls`, `src/data/ocr_benchmark_results.json`, `hybrid_det`): false accepts **0**; sent to review **19/40 (47.5%)** (digital 0/16 = 0.0%, scan 10/12 = 83.3%, photo 9/12 = 75.0%); gate-pass & fully correct **21/40**; mean **3.370 s**/invoice (median 4.329 s; by kind mean: digital 0.052 s, scan 4.487 s, photo 6.676 s). Extraction accuracy itself unchanged (core 100%, strict 95.0%, line items 100%) — only the review gate changed. Timing is within normal CPU run variance (gate itself adds only pure-Decimal arithmetic checks, <1 ms; an intermediate run on the same gate measured mean 1.589 s).
> - Gate rules added: line math (`qty*price == amount`), `sum(lines) == subtotal`, `subtotal + tax == total`, valid Malaysian SST rate (`DEFAULT_TAX_RATES` 0/5/6/8/10%), PO exists & belongs to same supplier (when DB context supplied), all core field confidences >= `FIELD_FLOOR` (0.75) and validated, plus human confirmation of `myinvois_uid` on OCR images (no offline checksum; `0`/`O` glyph ambiguity) and zero fidelity credit for GLM strings with no matching spatial OCR block.

*(Below is the pre-Stage-2 Stage-1 benchmark snapshot for reference.)*

All numbers below come from `src/data/ocr_benchmark_results.json`, produced by running `src/backend/scripts/run_ocr_benchmark.py` against `src/data/eval_corpus/labels.json` on the same machine and code version. No unmeasured or estimated numbers are included.

## Test corpus and hardware

- **40 labelled Malaysian supplier invoices** (synthetic Malaysian SME templates, deliberately varied layouts/labels/tax & MyInvois presence, rendered into three media types):
  - **16 digital PDFs** (embedded text layer)
  - **12 scanned PDFs** (image-only PDFs, rendered with blur/contrast noise, no text layer)
  - **12 phone photos** (`.jpg`, perspective rotation ~1.5–3°, lighting/contrast noise)
  - Labels include `myinvois_uid` on **32/40** invoices and `due_date` on **20/40** invoices; total **87** ground-truth line items.
- **Machine**: Windows 11, Intel i5 13th-gen laptop CPU, 16 GB RAM, NVIDIA RTX 4050 Laptop GPU (6 GB VRAM), Ollama 0.40.25.
- **Run mode**: `db=None` (pure extraction evaluation without database PO/supplier context; PO existence check not run during benchmark, supplier names parsed from document layout). Line items evaluated deterministically from spatial rows (LLM line-item extraction was **not** tested — only header fields).

## Metrics definitions (exact)

- **Per-field accuracy**: exact match for codes/alphanumeric (case/separator-insensitive for strings like PO/UID; invoice number compared via uppercase alphanumeric normalization), `Decimal` within RM 0.01 for money, ISO equality for dates. Scored **only over non-null ground-truth labels** (`due_date` denominator 20; `myinvois_uid` denominator 32; all other fields denominator 40). *Limitation: predictions on fields whose ground-truth label is null are not penalized in this metric.*
- **Line items exact**: per-invoice exact count requires all ground-truth lines matched 1-to-1 with `qty`, `unit_price`, and `amount` each within 0.01 AND predicted line count equal to ground-truth line count.
- **Zero-correction (core)**: exact match on the 7 core fields `invoice_number`, `supplier_name`, `invoice_date`, `po_number`, `subtotal`, `tax`, `total` (excludes `due_date` and `myinvois_uid`) AND all line items exact (`qty`, `unit_price`, `amount` within 0.01 and predicted count equal to GT count).
- **Zero-correction (strict)**: every non-null ground-truth header field (all 7 core fields plus `due_date` and `myinvois_uid` where present in GT) exact AND all line items exact. (Predictions for GT-null fields are not penalized.)
- **Gate-pass & correct / False accepts**: `gate_pass` = `len(res.fields) > 0` AND no extracted field is marked `pending_review` (`all_review_fields()` is empty). `gate_passed_and_correct` = `gate_pass` AND `strict_zero_corr`. `false_accepts` = `gate_pass` AND **not** `strict_zero_corr` (so a single misread `myinvois_uid` that passed the confidence gate counts as a false accept).

## Summary by OCR + parser option (40 invoices each)

| Option | Core zero-correction | Strict zero-correction | Line items exact | Mean s/invoice (median) | Gate-pass & correct | False accepts |
|---|---|---|---|---|---|---|
| **RapidOCR PP-OCRv5 mobile (CPU) + deterministic** | **97.5%** (39/40) | 87.5% (35/40) | **100%** (87/87) | 3.13 s (4.17 s) | 35 | 5 |
| **GLM-OCR 0.9B + RapidOCR layout + deterministic** (app default `glm_ocr`) | **100%** (40/40) | **97.5%** (39/40) | **100%** (87/87) | 3.69 s (4.89 s) | 39 | **1** |
| **Hybrid (RapidOCR + GLM on photos/missing) + deterministic** | **100%** (40/40) | 95.0% (38/40) | **100%** (87/87) | 3.77 s (5.04 s) | 38 | 2 |
| Hybrid + LLM `qwen2.5:0.5b` missing-only fallback | 100% (40/40) | 95.0% (38/40) | 100% (87/87) | 3.06 s (4.25 s) | 38 | 2 |
| Hybrid + LLM `qwen2.5:1.5b` missing-only fallback | 100% (40/40) | 95.0% (38/40) | 100% (87/87) | 3.18 s (4.17 s) | 38 | 2 |
| Hybrid OCR + LLM `qwen2.5:0.5b` **primary** header extraction | 25.0% (10/40) | 22.5% (9/40) | 100% (87/87)* | 4.55 s (5.51 s) | 8 | **25** |
| Hybrid OCR + LLM `qwen2.5:1.5b` **primary** header extraction | 77.5% (31/40) | 72.5% (29/40) | 100% (87/87)* | 4.55 s (5.75 s) | 29 | 7 |

\* Line items were extracted deterministically from spatial rows in all options — LLMs were only asked for header fields.

### Per-kind core zero-correction and mean seconds

| Option | Digital PDF (n=16) | Scanned PDF (n=12) | Phone photo (n=12) | Mean s: digital / scan / photo |
|---|---|---|---|---|
| RapidOCR PP-OCRv5 CPU | 100% (16/16) | 100% (12/12) | 91.7% (11/12) | 0.044 / 5.76 / 4.62 s |
| GLM-OCR + RapidOCR layout | 100% (16/16) | 100% (12/12) | 100% (12/12) | 0.06 / 6.58 / 5.65 s |
| Hybrid | 100% (16/16) | 100% (12/12) | 100% (12/12) | 0.031 / 6.46 / 6.07 s |

### Per-field accuracy (non-null GT denominators shown)

| Field (n) | RapidOCR det | GLM-OCR + layout det | Hybrid det | LLM primary 0.5b | LLM primary 1.5b |
|---|---|---|---|---|---|
| `invoice_number` (40) | 97.5% (39/40) | **100%** (40/40) | **100%** (40/40) | 90.0% | 97.5% |
| `supplier_name` (40) | **100%** | **100%** | **100%** | 100% | 100% |
| `po_number` (40) | **100%** | **100%** | **100%** | **27.5%** (11/40) | **100%** |
| `invoice_date` (40) | **100%** | **100%** | **100%** | 100% | 100% |
| `due_date` (20) | **100%** (20/20) | **100%** (20/20) | **100%** (20/20) | 100% | 100% |
| `subtotal` (40) | **100%** | **100%** | **100%** | 80.0% (32/40) | 80.0% (32/40) |
| `tax` (40) | **100%** | **100%** | **100%** | 92.5% | 100% |
| `total` (40) | **100%** | **100%** | **100%** | 97.5% | 100% |
| `myinvois_uid` (32) | 87.5% (28/32) | **96.9%** (31/32) | 93.8% (30/32) | 71.9% | 84.4% |

## Key measured findings

1. **Deterministic parsing beats small LLMs for structured invoices**: `qwen2.5:0.5b` primary header extraction scored only 27.5% on PO numbers and produced 25 false accepts. Even `qwen2.5:1.5b` produced 7 false accepts vs **1** for `glm_ocr` deterministic. This is why the default is deterministic parsing, with LLMs used only for grounded missing-field fallback.
2. **Missing-only LLM fallback did not fire on these 40 invoices** (`llm_used_invoices = 0` for both `hybrid_llm05` and `hybrid_llm15`): deterministic + OCR already extracted all fields in the LLM fallback trigger set. Their small timing differences (3.06–3.18 s vs 3.77 s) are run-to-run CPU/GPU cache variance, **not** LLM speedups. Missing-only LLM accuracy on genuinely missing fields is therefore **not measured** on this corpus (verified separately by unit test for hallucination rejection).
3. **CPU vs GPU**: RapidOCR PP-OCRv5 mobile on CPU (4 threads) averages 5.76 s/scan vs 6.58 s/scan for GLM-OCR supplement (which runs RapidOCR layout + GLM-OCR vision). Digital PDFs skip OCR entirely (~0.03–0.06 s).
4. **MyInvois UID is the hardest field on small text**: only residual field below 100% on `glm_ocr` (31/32 = 96.9%; one UID character misread on a noisy scan/photo), driving the 1 strict-only miss (39/40 strict = 97.5%). The 1 false accept is an invoice where that UID misread passed the confidence threshold — reinforcing the need for MyInvois checksum/registry verification before LHDN submission.
5. **Excluded from live benchmark — PaddleOCR-VL (0.9B)**: model weights verified **Apache-2.0** on Hugging Face (`PaddlePaddle/PaddleOCR-VL`), but not run live on this Windows no-Docker machine because: official Ollama tag does not exist (404); community Ollama tags are either text-only (`MedAIBase/PaddleOCR-VL`) or unlicensed repacks; official PaddlePaddle pipeline requires WSL/Docker on Windows. Not substituted with unverified repacks. Details in `THIRD_PARTY_NOTICES.md`.
