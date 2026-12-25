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


def _numbers(value) -> list[Decimal]:
    return [Decimal(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.\d{2}", str(value or ""))]


def _flatten(obj):
    if isinstance(obj, dict):
        for value in obj.values():
            yield from _flatten(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _flatten(value)
    else:
        yield obj


def _label_total(label) -> Decimal | None:
    candidates = []
    for value in _flatten(label):
        candidates.extend(_numbers(value))
    # Dataset annotations generally store totals under a total/price key; use
    # the largest money-like value as a conservative fallback.
    return max(candidates) if candidates else None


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
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be >= 0")
    results = {}
    temp_root = ROOT / ".pytest_tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(temp_root)) as td:
        temp = Path(td)
        for name in ("SROIE", "CORD", "Katanaml", "Czech", "AlroWilde"):
            rows = _rows(name, args.limit)
            measured = []
            for idx, (key, raw, label) in enumerate(rows):
                suffix = ".jpg" if raw[:3] == b"\xff\xd8\xff" else ".png"
                path = temp / f"{name}_{idx}{suffix}"
                path.write_bytes(raw)
                ext = run_invoice_extraction(str(path), "image/jpeg" if suffix == ".jpg" else "image/png", ocr_option="rapidocr")
                total = next((v.value for k, v in ext.fields.items() if k == "total"), None)
                expected = _label_total(label)
                correct = expected is not None and total is not None and abs(Decimal(str(total)) - expected) <= Decimal("0.02")
                gate_pass = not ext.requires_review
                measured.append({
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
                "rows": measured,
            }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"suite": "C1-open-datasets", "datasets": results}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
