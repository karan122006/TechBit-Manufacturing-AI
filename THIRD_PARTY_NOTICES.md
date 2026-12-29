# Third-Party Licences and Notices

Policy: TechBit uses only libraries and models with permissive licences — **MIT, BSD, or Apache-2.0** (plus standard permissive OSI licences like ISC, MIT-0, MIT-CMU where permitted by distribution policy). **No GPL, no AGPL, no non-commercial-only models.**

**Explicitly excluded:**
- **PyMuPDF / fitz** — AGPL-3.0 (or commercial). Removed from code; replaced with `pypdfium2`.
- **MinerU** — historically AGPL (AGPL-3.0). Not used, not installed, not called.

---

## 1. PDF Libraries

| Package / Library | Licence | Version / Verification | Source |
|---|---|---|---|
| `pypdfium2` | Apache-2.0 OR BSD-3-Clause (PDFium binary BSD-style + bundled third-party notices shipped in wheel `LICENSES/`) | Verified `importlib.metadata` & repo `LICENSES/Apache-2.0.txt` | https://github.com/pypdfium2-team/pypdfium2 |
| PDFium (bundled inside pypdfium2 wheel) | BSD-style + third-party notices (`LicenseRef-PdfiumThirdParty.txt` in wheel `LICENSES/`) | Bundled in official `pypdfium2` wheels | https://pdfium.googlesource.com/pdfium/ |
| `pdfplumber` | MIT | Verified `License` classifier & GitHub `LICENSE.txt` | https://github.com/jsvine/pdfplumber |
| `pdfminer.six` | MIT | Verified `importlib.metadata` (MIT) | https://github.com/pdfminer/pdfminer.six |
| `pypdf` | BSD-3-Clause | Verified `importlib.metadata` | https://github.com/py-pdf/pypdf |

## 2. OCR & Vision Libraries / Models

| Component | Licence | Verification Source |
|---|---|---|
| **GLM-OCR** (0.9B) — model weights (e.g., Ollama `glm-ocr` / `glm-ocr:q8_0`) | **MIT** | Verified on Hugging Face model card `zai-org/GLM-OCR` ("License: The GLM-OCR model is released under the MIT License") and zai-org GitHub README. |
| GLM-OCR SDK code & PP-DocLayoutV3 layout detector (only if full SDK pipeline used — we use Ollama, which does not load PP-DocLayoutV3) | Code: Apache-2.0; PP-DocLayoutV3: Apache-2.0 | Verified zai-org GitHub README / model card |
| **RapidOCR** (`rapidocr` 3.10.1) — code | **Apache-2.0** | Verified `importlib.metadata` (`License-Expression: Apache-2.0`) & RapidAI GitHub `LICENSE` |
| **PP-OCRv5 mobile models** used via RapidOCR: `ch_PP-OCRv5_det_mobile.onnx` (text detection) + `en_PP-OCRv5_rec_mobile.onnx` (English recognition), stored inside `.venv` | **Apache-2.0** | Verified RapidOCR official model licence policy ("All models registered in `rapidocr/default_models.yaml` are licensed under Apache License, Version 2.0... includes PP-OCRv5"). Upstream copyright Baidu / PaddlePaddle Authors. |
| **ONNX Runtime** (`onnxruntime`) | MIT | Verified `importlib.metadata` (MIT License) |
| **ONNX Runtime DirectML** (`onnxruntime-directml` 1.24.4 — replaces CPU-only `onnxruntime` distribution in `.venv` for benchmark GPU runs; RapidOCR runs `DmlExecutionProvider` on NVIDIA GPU, CPU fallback automatic when `OCR_USE_DML=0` or DML absent) | **MIT** | Verified `pip show onnxruntime-directml` (`License: MIT License`) and `pip check` ("No broken requirements found") |
| `opencv-python-headless` (OpenCV) | Apache-2.0 | Verified `importlib.metadata` (Apache 2.0) |
| `pillow` (Pillow / PIL) | MIT-CMU (permissive BSD-style) | Verified `importlib.metadata` (MIT-CMU) |
| `pyclipper` | MIT | Verified `importlib.metadata` (MIT) |
| `rapidfuzz` (4.0.1) — supplier fuzzy name scoring only (never auto-links fuzzy matches) | **MIT** | Verified `importlib.metadata` (`License-Expression: MIT`); installed locally in `.venv` |
| `shapely` | BSD-3-Clause | Verified `importlib.metadata` |
| `reportlab` (used for synthetic test invoice generation) | BSD (ReportLab BSD license) | Verified `importlib.metadata` (BSD) |
| **PP-OCRv5 multilingual mobile recognition models** used via RapidOCR (`latin_PP-OCRv5_rec_mobile`, `eslav_PP-OCRv5_rec_mobile`, `arabic_PP-OCRv5_rec_mobile`, `th_PP-OCRv5_rec_mobile`, `ch_PP-OCRv5_rec_mobile`) — downloaded into gitignored `src/data/external/ocr_models/` from RapidOCR's official ModelScope model repository | **Apache-2.0** | Verified RapidOCR `default_models.yaml` (`v3.10.0`) — all models registered there are Apache-2.0 (same policy as line above); upstream copyright PaddlePaddle Authors (Baidu). Detection continues to use bundled `ch_PP-OCRv5_det_mobile.onnx` |
| `arabic-reshaper` (3.1.0) — test-only Arabic text shaping for Stage 3 C2 generated PDFs (not imported by `app/`) | **MIT** | Verified `importlib.metadata` `License: MIT` (installed locally in `.venv`, recorded in `requirements-dev.txt`) |
| **Explicitly excluded (licence policy)**: `python-bidi` (optional `rapidocr[rtl]` dependency for visual RTL display reordering) | **LGPL** (classifier `License :: OSI Approved :: GNU Library or Lesser General Public License (LGPL)`) | **NOT installed, NOT imported, NOT used.** Verified via PyPI JSON metadata (`python-bidi` 0.6.12 classifiers). Arabic CTC recognition uses RapidOCR's Apache-2.0 ONNX model directly in logical character order (`Rec.lang_type` set so bidi display hook is skipped) and reverses per-segment for text matching — no LGPL dependency introduced |

### PaddleOCR-VL — Licence verified, runtime approach decision recorded

- **PaddleOCR-VL model weights & code**: **Apache-2.0** (verified Hugging Face `PaddlePaddle/PaddleOCR-VL` `LICENSE` file: Copyright (c) 2025 PaddlePaddle Authors, Apache-2.0).
- **Why not run via community Ollama repacks**: Official Ollama library has no `paddleocr-vl` tag. Community tags either lack image input (`MedAIBase/PaddleOCR-VL` lists Input = Text only) or are community repacks with no licence text attached on the Ollama tag page. Official PaddlePaddle runtime on Windows requires WSL/Docker for full pipeline — outside this prototype's no-Docker constraint.
- Documented transparently in benchmark report as **not benchmarked** (with reason), not substituted with unverified repacks.

---

## 3. Local LLMs via Ollama (for text-to-JSON field extraction fallback only)

| Model | Licence | Verification |
|---|---|---|
| `qwen2.5:0.5b` | **Apache-2.0** | Qwen2.5 0.5B official model card is Apache-2.0 |
| `qwen2.5:1.5b` (selected for grounded missing-field fallback — measured better than 0.5b) | **Apache-2.0** | Qwen2.5 1.5B official model card is Apache-2.0 |

---

## 4. Backend & Frontend Frameworks / Libraries

| Package | Licence | Notes |
|---|---|---|
| `fastapi` | MIT | |
| `starlette` | BSD-3-Clause | |
| `uvicorn` | BSD-3-Clause | |
| `sqlalchemy` | MIT | |
| `pydantic`, `pydantic_core`, `pydantic-settings` | MIT | |
| `python-jose` | MIT | |
| `passlib` | BSD-3-Clause | |
| `bcrypt` | Apache-2.0 | |
| `cryptography` | Apache-2.0 OR BSD-3-Clause | |
| `openpyxl`, `et_xmlfile` | MIT | |
| `pyarrow` 27.0.0 (Parquet reader for Stage 3 benchmark datasets — test/benchmark tooling only in `requirements-dev.txt`, never imported by `app/`) | **Apache-2.0** (`License-Expression: Apache-2.0` in `importlib.metadata`; Apache Arrow wheel also bundles third-party dependency notices inside wheel LICENSE files) | Verified `importlib.metadata.metadata("pyarrow")["License-Expression"]` |
| `httpx2`, `httpcore2` | BSD-3-Clause | |
| `pytest` | MIT | |
| `pytest-asyncio` | Apache-2.0 | |
| `playwright` 1.66.1 (E2E testing library) | Apache-2.0 | Verified `importlib.metadata` (`License-Expression: Apache-2.0`). Test-only dependency (`requirements-dev.txt`), never imported by `app/`. |
| `greenlet` 3.5.6 (dependency of `playwright` wheel) | Dual permissive (`MIT AND PSF-2.0`) | Verified `importlib.metadata` — both licences (MIT and PSF-2.0) are permissive. Test-only. |
| Chromium / Chrome Headless Shell (Playwright test browser binary, v1260, stored inside workspace `.playwright-browsers/`) | BSD-3-Clause (+ Chromium bundled third-party notices) | Test-only browser binary; never linked into or distributed with TechBit application code. |
| FFmpeg binary (bundled by Playwright for optional test video recording — NOT used by TechBit tests, video recording disabled) | LGPL-2.1-or-later (Playwright's ffmpeg build; unmodified third-party binary, dynamically separate, never invoked by TechBit) | Disclosure for completeness: LGPL (not GPL/AGPL) and strictly test-tooling, not part of the TechBit product or Python environment. |
| React, Vite, Tailwind CSS, TypeScript | MIT | npm frontend dependencies |
| shadcn/ui components (copied into `src/frontend/src/components/ui`), Radix UI, Recharts, clsx, tailwind-merge, tailwindcss-animate | MIT | https://github.com/shadcn-ui/ui and npm |
| class-variance-authority | Apache-2.0 | npm |
| @phosphor-icons/react, sonner | MIT | npm |
| `tqdm` (transitive via `rapidocr`) | Dual-licensed MPL-2.0 AND MIT | **Used under MIT terms** (tqdm license explicitly allows choosing MIT). Note recorded here for attribution clarity. |

Other small transitive packages in `.venv` verified via `importlib.metadata` classifiers: `colorama` (BSD), `setuptools` (MIT), `pillow` (MIT-CMU), `email-validator` (Unlicense — permissive public-domain dedication), `dnspython` (ISC — permissive BSD-like), `typing_extensions` (PSF-2.0 — permissive), `omegaconf` (BSD-3-Clause), `urllib3` (MIT), `requests` (Apache-2.0), `colorlog` (MIT), `opencv-python-headless` (Apache-2.0). **No GPL/AGPL packages are present in `.venv`.**

### Explicit licence disclosure note (MPL items)
- `certifi` (**MPL-2.0**, pulled by `requests` via `rapidocr`): Mozilla root CA certificate bundle (unmodified data file, weak file-level copyleft, not executable code). Used solely for TLS certificate verification when downloading models. Disclosed transparently; MPL-2.0 is not GPL or AGPL.
- `tqdm` (dual `MPL-2.0 AND MIT`, via `rapidocr`): dual-licensed, **used under MIT terms**.

---

## 5. Reference Repositories (read-only study only — code independently written)

- `references/ledgic` — MIT License, Copyright (c) 2026 Ali Haider Nadeem
- `references/invoice-to-pay-agent` — MIT License, Copyright (c) 2026 mshojaei77

No source code was copied verbatim from either repository.

## Figtree (font)

Figtree by Erik Kennedy, loaded from Google Fonts. SIL Open Font License 1.1. Used for headings and the Eunomic wordmark.

## Google and Microsoft logos

Files from `@iconify-json/logos` (Gil Barbara, CC0 1.0). The marks belong to Google LLC and Microsoft Corporation and appear only on their own sign-in buttons.
