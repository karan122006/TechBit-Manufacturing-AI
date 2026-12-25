"""Buyer self-test kit for local invoice files.

Usage:
  python scripts/try_your_invoices.py invoice.pdf photo.jpg --output docs/self_test_results.json

The command never approves, pays, uploads, or sends files anywhere.  It emits
field values, evidence, confidence, review status, and the tax verdict only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.invoice_pipeline import run_invoice_extraction
from app.services.tax_engine import validate_invoice_global


def inspect(path: Path) -> dict:
    suffix = path.suffix.lower()
    mime = {
        ".pdf": "application/pdf", ".png": "image/png",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    }.get(suffix, "application/octet-stream")
    if mime == "application/octet-stream":
        raise ValueError(f"unsupported file type: {path.name}")
    result = run_invoice_extraction(
        str(path), mime, ocr_option="hybrid", use_llm_fallback=False,
    )
    fields = {
        key: {
            "value": pf.value,
            "confidence": str(pf.confidence),
            "validation_status": pf.validation_status,
            "source": pf.source,
            "page": pf.evidence_dict().get("page"),
            "bbox": pf.evidence_dict().get("bbox"),
            "evidence_text": pf.evidence_dict().get("text"),
        }
        for key, pf in result.fields.items()
    }
    invoice = {k: fields.get(k, {}).get("value") for k in ("subtotal", "tax", "total", "currency")}
    tax = validate_invoice_global(
        invoice, result.line_items, doc_text=result.full_text,
        currency=invoice.get("currency"),
    )
    return {
        "file": str(path),
        "source_type": result.source_type,
        "ocr_engine": result.ocr_engine,
        "duration_seconds": round(result.duration_seconds, 4),
        "fields": fields,
        "line_items": result.line_items,
        "requires_review": result.requires_review,
        "review_fields": result.all_review_fields(),
        "tax_validation": tax,
        "safety": "No approval, payment, upload, or external network action performed.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    rows = []
    failures = 0
    for path in args.files:
        try:
            rows.append(inspect(path))
        except Exception as exc:
            failures += 1
            rows.append({"file": str(path), "error": str(exc)})
    payload = {"suite": "buyer-self-test", "files": rows}
    encoded = json.dumps(payload, indent=2, default=str) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(encoded)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
