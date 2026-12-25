"""Fast contract tests for the reproducible Stage 3 C1-C3 suite."""
from __future__ import annotations

from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[2] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from scripts.run_global_suite import run_c1, run_c2, run_c3


def test_c1_covers_all_tax_packs():
    result = run_c1()
    assert result["total"] == 22
    assert result["passed"] == 22


def test_c2_has_measurable_cases_and_review_unknowns():
    result = run_c2()
    assert result["total"] == 330
    assert result["passed"] == result["total"]
    assert any(r["kind"] == "unknown" and r["actual"] == "review" for r in result["rows"])


def test_c3_volume_is_deterministic_and_non_empty():
    result = run_c3(44)
    assert result["documents"] == 44
    assert result["captured_fields_and_line_cells"] >= 44 * 6
    assert result["documents_per_second"] > 0
