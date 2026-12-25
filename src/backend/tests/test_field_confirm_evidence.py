"""Confirming a field without changing it keeps its document evidence (highlight)."""
import json
from types import SimpleNamespace

from app.services.documents import _human_confirmation_evidence


def _prev(value, bbox):
    return SimpleNamespace(value=value, bbox=json.dumps(bbox) if bbox is not None else None)


def test_unchanged_value_keeps_source_box_and_marks_confirmed():
    ev = {"page": 1, "norm_bbox": [0.1, 0.2, 0.3, 0.25], "bbox": [10, 20, 30, 25],
          "text": "Due Date: 15/01/2027", "source": "ocr_rapidocr"}
    out = json.loads(_human_confirmation_evidence(_prev("2027-01-15", ev), "2027-01-15"))
    assert out["norm_bbox"] == ev["norm_bbox"]
    assert out["text"] == ev["text"]
    assert out["source"] == "ocr_rapidocr"
    assert out["confirmed_by"] == "human"


def test_changed_value_has_no_document_location():
    ev = {"page": 1, "norm_bbox": [0.1, 0.2, 0.3, 0.25], "text": "Total 100.00", "source": "rule"}
    out = json.loads(_human_confirmation_evidence(_prev("100.00", ev), "110.00"))
    assert out["norm_bbox"] is None and out["bbox"] is None
    assert out["source"] == "human" and out["text"] == "110.00"
    assert "confirmed_by" not in out


def test_no_previous_version_or_bad_evidence_falls_back_to_human_record():
    assert json.loads(_human_confirmation_evidence(None, "x"))["source"] == "human"
    bad = SimpleNamespace(value="x", bbox="not json")
    assert json.loads(_human_confirmation_evidence(bad, "x"))["source"] == "human"
