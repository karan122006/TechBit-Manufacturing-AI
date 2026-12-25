"""Measure the real extraction gate on five open invoice datasets.

Images are read from the locally downloaded, gitignored parquet/zip files.
The default limit is five documents per dataset so the command is repeatable
on a laptop; use --limit 0 for every available image.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "src" / "backend"
sys.path.insert(0, str(BACKEND))
from app.services.invoice_pipeline import run_invoice_extraction

DATA = ROOT / "src" / "data" / "external"


# Where each dataset's answer key keeps the invoice total, and how its numbers are written.
# (The old scorer took the largest "d.dd" number anywhere in the key: it missed comma decimals
# such as "$ 978,12" / "69 623,40" and read Indonesian "60.000" as 60.00, so Katanaml and Czech
# scored ~0% and CORD was understated regardless of what the extractor read.)
LABEL_TOTAL = {
    "SROIE": (("total",), "standard"),
    "CORD": (("gt_parse", "total", "total_price"), "european"),
    "Katanaml": (("gt_parse", "summary", "total_gross_worth"), "european"),
    "Czech": (("gt_parse", "total"), "european"),
}

_PO_REASON = re.compile(r"\bpo\b|po_number|purchase order", re.I)


def _label_total(name: str, label) -> Decimal | None:
    """The labelled total for one document, or None when the dataset or document has none."""
    from app.services.money_locale import parse_money_decimal

    if name not in LABEL_TOTAL or label is None:
        return None
    keys, style = LABEL_TOTAL[name]
    node = json.loads(label) if isinstance(label, str) else label
    for k in keys:
        if not isinstance(node, dict) or k not in node:
            return None
        node = node[k]
    if isinstance(node, list):
        node = node[0] if node else None
    text = re.sub(r"[^\d.,\s-]", "", str(node or "")).strip()
    try:
        return parse_money_decimal(text, style=style) if text else None
    except Exception:
        return None


def _reason_kind(reason: str) -> str:
    """Short bucket for a review reason ('gate:PO check failed: ...' -> 'PO check failed')."""
    r = reason[5:] if reason.startswith("gate:") else f"low-confidence field {reason}"
    return r.split(":")[0].split("(")[0].strip()[:60]


def _rows(name: str, limit: int):
    if name == "AlroWilde":
        rows = []
        for archive in sorted((DATA / "alrowilde").glob("*.zip")):
            with zipfile.ZipFile(archive) as z:
                images = [n for n in z.namelist() if n.lower().endswith((".jpg", ".jpeg", ".png"))]
                for image in images[: max(0, limit - len(rows)) if limit else None]:
                    rows.append((image, z.read(image), None))
            if limit and len(rows) >= limit:
                break
        return rows
    files = {
        "SROIE": DATA / "sroie" / "test.parquet",
        "CORD": DATA / "cord_v2" / "test.parquet",
        "Katanaml": DATA / "katanaml" / "test.parquet",
        "Czech": DATA / "czech" / "val.parquet",
    }
    table = pq.read_table(files[name])
    n = table.num_rows if not limit else min(limit, table.num_rows)
    rows = []
    for row in table.slice(0, n).to_pylist():
        label = row.get("entities") or row.get("ground_truth")
        image = row["image"]
        rows.append((row.get("key") or row.get("file_name") or "image", image["bytes"], label))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100, help="documents per dataset; 0 means all")
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "open_dataset_results.json")
    parser.add_argument("--datasets", default="SROIE,CORD,Katanaml,Czech,AlroWilde", help="comma-separated subset")
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be >= 0")
    results = {}
    temp_root = ROOT / ".pytest_tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(temp_root)) as td:
        temp = Path(td)
        for name in [d.strip() for d in args.datasets.split(",") if d.strip()]:
            rows = _rows(name, args.limit)
            measured = []
            for idx, (key, raw, label) in enumerate(rows):
                suffix = ".jpg" if raw[:3] == b"\xff\xd8\xff" else ".png"
                path = temp / f"{name}_{idx}{suffix}"
                path.write_bytes(raw)
                ext = run_invoice_extraction(str(path), "image/jpeg" if suffix == ".jpg" else "image/png", ocr_option="rapidocr")
                total = next((v.value for k, v in ext.fields.items() if k == "total"), None)
                expected = _label_total(name, label)
                correct = expected is not None and total is not None and abs(Decimal(str(total)) - expected) <= Decimal("0.02")
                gate_pass = not ext.requires_review
                reasons = list(ext.all_review_fields()) if ext.requires_review else []
                measured.append({
                    "review_reasons": sorted({_reason_kind(r) for r in reasons}),
                    "review_without_po_requirement": any(not _PO_REASON.search(r) for r in reasons),
                    "expected_total": str(expected) if expected is not None else None,
                    "extracted_total": str(total) if total is not None else None,
                    "key": str(key), "review": ext.requires_review,
                    "gate_pass": gate_pass, "expected_total_available": expected is not None,
                    "total_correct": correct, "false_accept": bool(gate_pass and expected is not None and not correct),
                    "duration_seconds": round(ext.duration_seconds, 4),
                })
            comparable = [r for r in measured if r["expected_total_available"]]
            results[name] = {
                "documents": len(measured),
                "passed_automatically": sum(r["gate_pass"] for r in measured),
                "reviewed_documents": sum(r["review"] for r in measured),
                "review_rate": round(sum(r["review"] for r in measured) / len(measured), 4) if measured else None,
                "false_accepts": sum(r["false_accept"] for r in measured),
                "false_accept_rate_comparable": round(sum(r["false_accept"] for r in comparable) / len(comparable), 4) if comparable else None,
                "total_accuracy_comparable": round(sum(r["total_correct"] for r in comparable) / len(comparable), 4) if comparable else None,
                "mean_seconds": round(sum(r["duration_seconds"] for r in measured) / len(measured), 4) if measured else None,
                # Receipts carry no PO number and the gate requires one, so every receipt is reviewed by
                # design; this rate shows how many would still need review if PO matching were not required.
                "review_rate_without_po_requirement": round(sum(r["review_without_po_requirement"] for r in measured) / len(measured), 4) if measured else None,
                "review_reason_counts": dict(sorted(__import__("collections").Counter(k for r in measured for k in r["review_reasons"]).items(), key=lambda kv: -kv[1])),
                "rows": measured,
            }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"suite": "C1-open-datasets", "datasets": results}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
