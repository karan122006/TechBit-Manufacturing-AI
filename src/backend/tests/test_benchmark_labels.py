"""C1 benchmark scorer reads each dataset's labelled total (the old scorer scored Katanaml/Czech ~0%)."""
import importlib.util
import json
import pathlib
from decimal import Decimal

import pytest

pytest.importorskip("pyarrow")
_spec = importlib.util.spec_from_file_location(
    "bench", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "run_open_dataset_benchmark.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def test_label_totals_per_dataset():
    kat = json.dumps({"gt_parse": {"summary": {"total_net_worth": "$ 889,20", "total_gross_worth": "$ 978,12"},
                                   "items": [{"item_net_price": "444,60"}]}})
    assert bench._label_total("Katanaml", kat) == Decimal("978.12")
    assert bench._label_total("Czech", {"gt_parse": {"total": "69 623,40"}}) == Decimal("69623.40")
    cord = json.dumps({"gt_parse": {"total": {"total_price": "60.000", "menuqty_cnt": "2.00"}}})
    assert bench._label_total("CORD", cord) == Decimal("60000")
    assert bench._label_total("SROIE", {"company": "OJC", "total": "193.00"}) == Decimal("193.00")


def test_missing_total_is_not_guessed():
    assert bench._label_total("Czech", {"gt_parse": {"invoice_number": "2024-1"}}) is None
    assert bench._label_total("AlroWilde", None) is None
