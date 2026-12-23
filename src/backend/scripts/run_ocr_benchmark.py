"""OCR / extraction benchmark on 40 Malaysian supplier invoices (real measured numbers).

Measures for each option:
  - Per-field exact-match accuracy (normalized for codes; exact Decimal for money; ISO for dates)
  - Line-item accuracy (numeric qty/unit_price/amount per GT line, and full-line exact)
  - Share of invoices needing no correction (strict: every non-null GT header field + all line items exact)
  - Seconds per invoice (mean and median, measured wall clock; engine warm-up reported separately)

Saves results to data/ocr_benchmark_results.json and prints a markdown table.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

backend = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend))

from app.services.invoice_pipeline import run_invoice_extraction
from app.services.field_parser import parse_date_str

CORPUS_DIR = backend.parent / "data" / "eval_corpus"
BASE_DIR = backend.parent
OUT_JSON = BASE_DIR / "data" / "ocr_benchmark_results.json"


def _alnum(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _code_norm(s: str) -> str:
    import re
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def field_correct(fname: str, pred_val, gt_val) -> bool:
    if gt_val is None:
        return True  # not in GT -> skip (missing GT fields not penalized; extra fields tracked separately)
    if pred_val is None:
        return False

    if fname in ("invoice_date", "due_date"):
        return parse_date_str(pred_val) == gt_val

    if fname in ("subtotal", "tax", "total"):
        try:
            return abs(Decimal(str(pred_val)) - Decimal(str(gt_val))) <= Decimal("0.01")
        except Exception:
            return False

    if fname == "supplier_name":
        return _alnum(pred_val) == _alnum(gt_val)

    return _code_norm(pred_val) == _code_norm(gt_val)


def match_lines(pred_lines: list[dict], gt_lines: list[dict]) -> list[int | None]:
    """One-to-one greedy matching of predicted lines to GT lines by numeric similarity."""
    mapping: list[int | None] = [None] * len(gt_lines)
    used_pred = set()
    # Prefer pairs where qty and amount both match closely
    candidates = []
    for gi, g in enumerate(gt_lines):
        for pi, p in enumerate(pred_lines):
            try:
                q_diff = abs(Decimal(str(p["qty"])) - Decimal(str(g["qty"])))
                a_diff = abs(Decimal(str(p["amount"])) - Decimal(str(g["amount"])))
            except Exception:
                continue
            cost = float(q_diff) + float(a_diff)
            candidates.append((cost, gi, pi))
    candidates.sort(key=lambda x: x[0])
    for cost, gi, pi in candidates:
        if mapping[gi] is None and pi not in used_pred:
            mapping[gi] = pi
            used_pred.add(pi)
    return mapping


def evaluate_option(name: str, ocr_option: str, use_llm_fallback: bool, labels: list[dict], llm_model: str = "qwen2.5:0.5b", field_mode: str = "deterministic") -> dict:
    per_field_totals: dict[str, int] = {}
    per_field_correct: dict[str, int] = {}

    line_field_totals = {"qty": 0, "unit_price": 0, "amount": 0}
    line_field_correct = {"qty": 0, "unit_price": 0, "amount": 0}
    gt_lines_total = 0
    gt_lines_exact = 0

    zero_corr_count = 0
    zero_corr_no_opt_count = 0
    zero_corr_by_kind = {"digital_pdf": [0, 0], "scanned_pdf": [0, 0], "phone_photo": [0, 0]}
    llm_used_count = 0
    times_all: list[float] = []
    times_by_kind: dict[str, list[float]] = {"digital_pdf": [], "scanned_pdf": [], "phone_photo": []}
    gate_passed_and_correct = 0
    false_accepts = 0  # pipeline says no review needed (all fields validated) but a field is wrong

    detail_rows = []

    for idx, item in enumerate(labels):
        fp = str(BASE_DIR / item["file"])
        t0 = time.perf_counter()
        try:
            res = run_invoice_extraction(
                fp, item["mime"], db=None, org_id=None,
                ocr_option=ocr_option, use_llm_fallback=use_llm_fallback, llm_model=llm_model, field_mode=field_mode,
            )
        except Exception as e:
            print(f"  [ERROR] {item['file']}: {e}")
            from app.services.invoice_pipeline import InvoiceExtractionResult
            res = InvoiceExtractionResult()
        wall = time.perf_counter() - t0
        times_all.append(wall)
        times_by_kind[item["kind"]].append(wall)
        if res.used_llm_fallback:
            llm_used_count += 1

        gt_f = item["fields"]
        pred_vals = {k: pf.value for k, pf in res.fields.items()}
        detail = {}

        this_invoice_wrong_required = False
        this_invoice_any_wrong = False

        # All GT fields scored individually
        for fname, gt_v in gt_f.items():
            if gt_v is None:
                continue
            per_field_totals[fname] = per_field_totals.get(fname, 0) + 1
            ok = field_correct(fname, pred_vals.get(fname), gt_v)
            if ok:
                per_field_correct[fname] = per_field_correct.get(fname, 0) + 1
            detail[fname] = (ok, pred_vals.get(fname), gt_v)
            if not ok:
                this_invoice_any_wrong = True
                if fname != "myinvois_uid" and fname != "due_date":
                    this_invoice_wrong_required = True

        # Line items
        mapping = match_lines(res.line_items, item["lines"])
        all_lines_exact = len(res.line_items) == len(item["lines"])
        all_lines_num_exact = len(res.line_items) == len(item["lines"])
        for gi, pi in enumerate(mapping):
            gt_l = item["lines"][gi]
            gt_lines_total += 1
            line_fields_exact = False
            if pi is None:
                line_fields_exact = False
            else:
                p_l = res.line_items[pi]
                q_ok = abs(Decimal(str(p_l["qty"])) - Decimal(str(gt_l["qty"]))) <= Decimal("0.01")
                p_ok = abs(Decimal(str(p_l["unit_price"])) - Decimal(str(gt_l["unit_price"]))) <= Decimal("0.01")
                a_ok = abs(Decimal(str(p_l["amount"])) - Decimal(str(gt_l["amount"]))) <= Decimal("0.01")
                line_fields_exact = q_ok and p_ok and a_ok
                if q_ok:
                    line_field_correct["qty"] += 1
                if p_ok:
                    line_field_correct["unit_price"] += 1
                if a_ok:
                    line_field_correct["amount"] += 1
            for k in line_field_totals:
                line_field_totals[k] += 1

            if line_fields_exact:
                gt_lines_exact += 1
            else:
                all_lines_num_exact = False
                this_invoice_any_wrong = True
                this_invoice_wrong_required = True

        # Strict zero-correction: every GT non-null field + all lines (qty/price/amount) exact
        zc_strict = not this_invoice_any_wrong
        # Practical zero-correction on core fields (invoice number, supplier, dates, PO, totals + lines)
        core_ok = all(
            detail[fname][0] for fname in ("invoice_number", "supplier_name", "invoice_date", "po_number", "subtotal", "tax", "total")
            if fname in detail
        ) and all_lines_num_exact

        if zc_strict:
            zero_corr_count += 1
        if core_ok:
            zero_corr_no_opt_count += 1

        zero_corr_by_kind[item["kind"]][1] += 1
        if core_ok:
            zero_corr_by_kind[item["kind"]][0] += 1

        # Gate check: did pipeline send anything to review? (all extracted fields validated)
        needs_review = len(res.all_review_fields()) > 0
        gate_pass = (not needs_review) and len(res.fields) > 0
        if gate_pass and zc_strict:
            gate_passed_and_correct += 1
        if gate_pass and not zc_strict:
            false_accepts += 1

        detail_rows.append({
            "file": item["file"], "kind": item["kind"], "seconds": round(wall, 3),
            "ocr_engine": res.ocr_engine, "used_llm": res.used_llm_fallback,
            "needs_review": needs_review,
            "strict_zero_corr": zc_strict, "core_zero_corr": core_ok,
            "wrong_fields": [k for k, (ok, _, _) in detail.items() if not ok],
            "lines_gt": len(item["lines"]), "lines_pred": len(res.line_items),
        })

    total_docs = len(labels)
    field_acc = {f: round(per_field_correct.get(f, 0) / per_field_totals[f] * 100, 1) for f in sorted(per_field_totals)}
    mean_s = statistics.mean(times_all)
    median_s = statistics.median(times_all)
    # Also measure speed excluding first 2 (warmup) for reference
    steady = times_all[2:] if len(times_all) > 4 else times_all

    return {
        "name": name,
        "ocr_option": ocr_option,
        "use_llm_fallback": use_llm_fallback,
        "llm_model": llm_model if use_llm_fallback else None,
        "total_invoices": total_docs,
        "per_field_accuracy_pct": field_acc,
        "per_field_counts": {f: [per_field_correct.get(f, 0), per_field_totals[f]] for f in sorted(per_field_totals)},
        "line_item_qty_acc_pct": round(line_field_correct["qty"] / max(line_field_totals["qty"], 1) * 100, 1),
        "line_item_price_acc_pct": round(line_field_correct["unit_price"] / max(line_field_totals["unit_price"], 1) * 100, 1),
        "line_item_amount_acc_pct": round(line_field_correct["amount"] / max(line_field_totals["amount"], 1) * 100, 1),
        "line_item_exact_acc_pct": round(gt_lines_exact / max(gt_lines_total, 1) * 100, 1),
        "gt_lines_exact": [gt_lines_exact, gt_lines_total],
        "zero_correction_strict_pct": round(zero_corr_count / total_docs * 100, 1),
        "zero_correction_core_pct": round(zero_corr_no_opt_count / total_docs * 100, 1),
        "zero_correction_core_by_kind": {
            k: [v[0], v[1], round(v[0] / max(v[1], 1) * 100, 1)] for k, v in zero_corr_by_kind.items()
        },
        "mean_seconds_per_invoice": round(mean_s, 3),
        "median_seconds_per_invoice": round(median_s, 3),
        "steady_mean_seconds": round(statistics.mean(steady), 3),
        "mean_seconds_by_kind": {k: round(statistics.mean(v), 3) for k, v in times_by_kind.items()},
        "llm_used_invoices": llm_used_count,
        "gate_passed_and_correct_count": gate_passed_and_correct,
        "false_accepts_count": false_accepts,
        "details": detail_rows,
    }


def print_summary(r: dict):
    print(f"\n=== {r['name']} ===")
    print("Per-field accuracy %:", r["per_field_accuracy_pct"])
    print(f"Line items exact (qty+price+amt): {r['line_item_exact_acc_pct']}% ({r['gt_lines_exact'][0]}/{r['gt_lines_exact'][1]})")
    print(f"Zero-correction (core fields+lines): {r['zero_correction_core_pct']}% | strict all fields: {r['zero_correction_strict_pct']}%")
    print(f"Zero-correction core by kind: {r['zero_correction_core_by_kind']}")
    print(f"Seconds/invoice: mean={r['mean_seconds_per_invoice']}, median={r['median_seconds_per_invoice']}, by_kind={r['mean_seconds_by_kind']}")
    print(f"LLM used on {r['llm_used_invoices']} invoices | Gate-pass & fully correct: {r['gate_passed_and_correct_count']} | False accepts: {r['false_accepts_count']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--options", default="rapidocr_det,glm_ocr_det,hybrid_det")
    args = parser.parse_args()

    labels = json.loads((CORPUS_DIR / "labels.json").read_text(encoding="utf-8"))
    all_results: dict = {}
    if OUT_JSON.exists():
        all_results = json.loads(OUT_JSON.read_text(encoding="utf-8"))

    option_specs = {
        "rapidocr_det": ("RapidOCR PP-OCRv5 mobile (CPU) + deterministic parser", "rapidocr", False, "qwen2.5:0.5b", "deterministic"),
        "glm_ocr_det": ("GLM-OCR 0.9B + RapidOCR layout + deterministic parser", "glm_ocr", False, "qwen2.5:0.5b", "deterministic"),
        "hybrid_det": ("Hybrid (RapidOCR + GLM on photos/missing) + deterministic parser", "hybrid", False, "qwen2.5:0.5b", "deterministic"),
        "llm_primary_05": ("Hybrid OCR + LLM qwen2.5:0.5b primary header extraction", "hybrid", True, "qwen2.5:0.5b", "llm_primary"),
        "llm_primary_15": ("Hybrid OCR + LLM qwen2.5:1.5b primary header extraction", "hybrid", True, "qwen2.5:1.5b", "llm_primary"),
        "hybrid_llm05": ("Hybrid + LLM qwen2.5:0.5b missing-only fallback", "hybrid", True, "qwen2.5:0.5b", "llm_missing"),
        "hybrid_llm15": ("Hybrid + LLM qwen2.5:1.5b missing-only fallback", "hybrid", True, "qwen2.5:1.5b", "llm_missing"),
    }

    for key in args.options.split(","):
        key = key.strip()
        if not key:
            continue
        if key not in option_specs:
            print(f"Unknown option: {key}")
            continue
        label, ocr_opt, use_llm, llm_m, fmode = option_specs[key]
        print(f"\nRunning benchmark: {label} on {len(labels)} invoices...")
        res = evaluate_option(label, ocr_opt, use_llm, labels, llm_model=llm_m, field_mode=fmode)
        print_summary(res)
        all_results[key] = res
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(all_results, indent=2), encoding="utf-8")

    print(f"\nSaved results to {OUT_JSON}")


if __name__ == "__main__":
    main()
