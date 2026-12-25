"""Invoice line -> PO line linking (extracted from create_invoice_from_document in A2)."""
from types import SimpleNamespace as L

from app.services.documents import link_po_lines


def pl(id_, desc, sku=None):
    return L(id=id_, description=desc, sku=sku)


def test_sku_match_wins():
    po = [pl(1, "Hydraulic hose", "HH-1"), pl(2, "Hex bolts", "HB-2")]
    assert link_po_lines(po, [{"description": "whatever", "sku": "hb-2"}]) == [2]


def test_description_overlap_at_least_25_percent():
    po = [pl(1, "Hydraulic Hose 3/4 inch"), pl(2, "M6 Hex Socket Bolts")]
    assert link_po_lines(po, [{"description": "M6 hex bolts"}, {"description": "hydraulic hose"}]) == [2, 1]


def test_single_po_line_and_positional_fallbacks():
    assert link_po_lines([pl(7, "Spindle")], [{"description": "zzz"}]) == [7]
    po = [pl(1, "aaa"), pl(2, "bbb")]
    assert link_po_lines(po, [{"description": "xx"}, {"description": "yy"}]) == [1, 2]
    assert link_po_lines(po, [{"description": "xx"}]) == [None]
    assert link_po_lines([], [{"description": "xx"}]) == [None]
