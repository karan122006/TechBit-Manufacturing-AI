"""Supplier, PO and GRN imports from AutoCount-style, SQL Account-style and hand-made spreadsheets.

The AutoCount and SQL Account layouts here follow their standard listing exports (header names,
day-first dates, thousands separators, a report title above the header, a totals footer). They must
be re-checked against real customer exports; see app/services/import_columns.py.
"""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from app.models.goods_receipt import GoodsReceipt, QualityInspection, GoodsReceiptLine
from app.models.invoice import Invoice
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.services.import_columns import normalise, parse_date, parse_number
from app.services.integrations import AutoCountConnector, to_xlsx_bytes
from tests.test_integrations_deadlines import client_env  # noqa: F401  (fixture)

AUTOCOUNT_CREDITORS = (
    "Creditor Listing\r\n"
    "Kilang Presisi Sdn Bhd\r\n"
    "\r\n"
    "AccNo,CompanyName,TaxRegisterNo,SSTRegisterNo,EmailAddress,Phone1\r\n"
    "400-B001,Berjaya Bearings Sdn Bhd,C2584563200,W10-1808-31000001,ar@berjaya.my,03-5555 1234\r\n"
    "400-S002,Sinar Steel Trading,IG21136626090,,billing@sinar.my,\r\n"
).encode()

AUTOCOUNT_PO = (
    "DocNo,DocDate,CreditorCode,CreditorName,ItemCode,Description,Qty,UOM,UnitPrice,SubTotal,CurrencyCode\r\n"
    'PO-24001,03/12/2026,400-B001,Berjaya Bearings Sdn Bhd,BRG-6204,Ball bearing 6204-2RS,"1,200",PCS,14.75,"17,700.00",MYR\r\n'
    "PO-24001,03/12/2026,400-B001,Berjaya Bearings Sdn Bhd,BRG-6205,Ball bearing 6205-2RS,500,PCS,16.20,\"8,100.00\",MYR\r\n"
    ",,,,,Total,,,,\"25,800.00\",\r\n"
).encode()

AUTOCOUNT_GRN = (
    "DocNo,DocDate,CreditorCode,FromDocNo,ItemCode,Qty,UOM,Rejected\r\n"
    "GRN-24001,15/12/2026,400-B001,PO-24001,BRG-6204,1200,PCS,40\r\n"
    "GRN-24001,15/12/2026,400-B001,PO-24001,BRG-6205,300,PCS,0\r\n"
).encode()

SQL_ACCOUNT_PO = (
    "DOCNO;DOCDATE;CODE;COMPANYNAME;ITEMCODE;DESCRIPTION;QTY;UOM;UNITPRICE;AMOUNT\r\n"
    "PO-88;28.11.2026;S-0042;Sinar Steel Trading;STL-12;Mild steel bar 12mm;2.000,00;KG;3.10;6200.00\r\n"
).encode()


def _post(client, headers, kind, name, data):
    r = client.post(f"/api/v1/integrations/import/{kind}", files={"file": (name, data, "text/csv")}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_value_parsing():
    assert parse_number("1,234.50") == parse_number("1234.5") == parse_number("1.234,50")
    assert parse_number("1,200") == 1200 and parse_number("2.000,00") == 2000 and parse_number("12,5") == parse_number("12.5")
    assert parse_number("(12.00)") == -12
    assert parse_number("RM 99") == 99
    assert parse_number("") is None
    assert parse_date("03/12/2026") == date(2026, 12, 3)  # day first, as Malaysian exports
    assert parse_date("12/31/2026") == date(2026, 12, 31)  # month first only when day-first is impossible
    assert parse_date("28.11.2026") == date(2026, 11, 28)
    assert parse_date("2026-12-03T00:00:00") == date(2026, 12, 3)


def test_report_title_lines_are_skipped_and_columns_reported():
    n = normalise(AUTOCOUNT_CREDITORS, "creditors.csv", "supplier")
    assert n["header_row"] == 4
    assert n["recognised"]["code"] == "AccNo" and n["recognised"]["name"] == "CompanyName"
    assert "Phone1" in n["ignored"]
    assert [r["name"] for r in n["rows"]] == ["Berjaya Bearings Sdn Bhd", "Sinar Steel Trading"]


def test_autocount_creditors_then_po_then_grn(client_env):  # noqa: F811
    client, headers, S, org = client_env
    r = _post(client, headers, "suppliers", "creditors.csv", AUTOCOUNT_CREDITORS)
    assert r["created"] == 2 and not r["errors"]

    r = _post(client, headers, "purchase-orders", "po.csv", AUTOCOUNT_PO)
    assert r["pos_created"] == 1 and not r["errors"], r
    # importing the same file again changes nothing
    assert _post(client, headers, "purchase-orders", "po.csv", AUTOCOUNT_PO)["skipped_existing"] == 1

    r = _post(client, headers, "goods-receipts", "grn.csv", AUTOCOUNT_GRN)
    assert r["grns_created"] == 1 and not r["errors"], r

    with S() as db:
        org_id = UUID(org["id"])
        sups = db.query(Supplier).filter(Supplier.org_id == org_id).all()
        assert len(sups) == 2, "the PO must reuse the imported creditor (by code), not create a new supplier"
        b = next(s for s in sups if s.accounting_code == "400-B001")
        assert b.tax_id == "C2584563200" and b.sst_number == "W10-1808-31000001"
        po = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == "PO-24001").one()
        assert po.supplier_id == b.id and po.ordered_at == date(2026, 12, 3)
        assert [(l.sku, float(l.qty_ordered), float(l.unit_price)) for l in sorted(po.lines, key=lambda l: l.line_no)] == [
            ("BRG-6204", 1200.0, 14.75), ("BRG-6205", 500.0, 16.2)]
        grn = db.query(GoodsReceipt).filter(GoodsReceipt.grn_number == "GRN-24001").one()
        lines = db.query(GoodsReceiptLine).filter(GoodsReceiptLine.grn_id == grn.id).all()
        by_line = {l.po_line_id: l for l in lines}
        first_po_line = next(l for l in po.lines if l.sku == "BRG-6204")
        insp = db.query(QualityInspection).filter(QualityInspection.grn_line_id == by_line[first_po_line.id].id).one()
        assert float(insp.qty_accepted) == 1160.0 and float(insp.qty_rejected) == 40.0


def test_sql_account_semicolon_export_with_european_numbers(client_env):  # noqa: F811
    client, headers, S, org = client_env
    r = _post(client, headers, "purchase-orders", "po.csv", SQL_ACCOUNT_PO)
    assert r["columns_recognised"]["supplier_code"] == "CODE" and r["pos_created"] == 1, r
    with S() as db:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.po_number == "PO-88").one()
        sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).one()
        assert sup.accounting_code == "S-0042" and sup.display_name == "Sinar Steel Trading"
        assert po.ordered_at == date(2026, 11, 28)
        assert float(po.lines[0].qty_ordered) == 2000.0


def test_excel_export_and_bad_lines_are_reported_not_guessed(client_env):  # noqa: F811
    client, headers, S, org = client_env
    xlsx = to_xlsx_bytes(
        ["PO Number", "Supplier", "Order Date", "Item Code", "Description", "Quantity", "Unit Price"],
        [["PO-X1", "Mega Fasteners", "2026-12-01", "BLT-8", "Bolt M8", 100, 0.5],
         ["PO-X2", "Mega Fasteners", "2026-12-01", "BLT-10", "Bolt M10", "", 0.7]],
    )
    r = client.post("/api/v1/integrations/import/purchase-orders",
                    files={"file": ("po.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    headers=headers).json()
    assert r["pos_created"] == 1
    assert any("PO-X2" in e and "quantity" in e for e in r["errors"])


def test_grn_line_that_cannot_be_linked_is_reported(client_env):  # noqa: F811
    client, headers, S, org = client_env
    _post(client, headers, "purchase-orders", "po.csv", AUTOCOUNT_PO)
    bad = b"GRN No,PO No,Item Code,Qty Received\r\nGRN-9,PO-24001,UNKNOWN-ITEM,10\r\n"
    r = _post(client, headers, "goods-receipts", "grn.csv", bad)
    assert r["grns_created"] == 0 and any("which PO line" in e for e in r["errors"])


def test_accounting_export_has_only_approved_invoices_and_the_creditor_code(client_env):  # noqa: F811
    client, headers, S, org = client_env
    _post(client, headers, "suppliers", "creditors.csv", AUTOCOUNT_CREDITORS)
    with S() as db:
        org_id = UUID(org["id"])
        sup = db.query(Supplier).filter(Supplier.accounting_code == "400-B001").one()
        from app.models.invoice import Document
        for num, status in (("INV-OK", "approved"), ("INV-OPEN", "exception")):
            doc = Document(org_id=org_id, sha256=num.ljust(64, "0"), mime="application/pdf", original_filename=f"{num}.pdf",
                           storage_path=f"/tmp/{num}.pdf", received_at=datetime(2026, 12, 20))
            db.add(doc)
            db.flush()
            db.add(Invoice(org_id=org_id, document_id=doc.id, supplier_id=sup.id, invoice_number=num, invoice_number_norm=num,
                           currency="MYR", total=100, status=status, invoice_date=date(2026, 12, 20)))
        db.commit()
        text = AutoCountConnector().export_purchase_invoices_csv(db, org_id).decode("utf-8-sig")
    assert "INV-OK" in text and "INV-OPEN" not in text
    assert "400-B001" in text
