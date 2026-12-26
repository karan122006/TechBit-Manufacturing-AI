"""Read supplier, purchase-order and goods-receipt spreadsheets whatever software exported them.

Manufacturers export from AutoCount, SQL Account or their own Excel files. The same thing has many
column names (AutoCount: DocNo, DocDate, CreditorCode, ItemCode, Qty; SQL Account: DOCNO, DOCDATE,
CODE, COMPANYNAME, ITEMCODE, QTY; spreadsheets: "PO Number", "Supplier", "Unit Price"). Each kind of
import has one list of names per field; headers are compared ignoring case, spaces and punctuation.
Report-style exports with title lines above the header are handled by finding the header row.

The AutoCount and SQL Account names come from their standard listing/export layouts and must be
confirmed against real export files from customers; add any new name to the lists below (the
importer reports every column it did not recognise, so a missed name is visible).
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from openpyxl import load_workbook


def canon(header: Any) -> str:
    """'PO No.' -> 'pono'; 'Creditor Code' -> 'creditorcode'."""
    return re.sub(r"[^a-z0-9]", "", str(header or "").lower())


FIELDS: dict[str, dict[str, list[str]]] = {
    "supplier": {
        "name": ["name", "suppliername", "displayname", "companyname", "creditorname", "supplier", "vendorname", "vendor"],
        "code": ["code", "accno", "acccode", "accountno", "creditorcode", "creditoraccno", "suppliercode", "vendorcode"],
        "legal_name": ["legalname", "registeredname", "companyname2", "desc2"],
        "tax_id": ["taxid", "tin", "tinno", "taxidentificationno", "taxregisterno", "taxregno", "gstno", "gstregisterno",
                   "gstregno", "gstin", "gstinnumber"],
        "sst_number": ["sstnumber", "sstno", "sstregisterno", "sstregno", "salestaxno", "servicetaxno", "sstregistrationno"],
        "email": ["email", "emailaddress", "contactemail", "email1"],
        "bank_last4": ["bankaccountlast4", "banklast4", "bankaccno", "bankaccount", "bankaccountno"],
    },
    "po": {
        "po_number": ["ponumber", "pono", "docno", "documentno", "purchaseorderno", "purchaseorder", "po"],
        "supplier_code": ["creditorcode", "suppliercode", "code", "acccode", "accno", "vendorcode"],
        "supplier_name": ["suppliername", "supplier", "creditorname", "companyname", "name", "vendor", "vendorname"],
        "supplier_id": ["supplierid"],
        "ordered_at": ["orderedat", "podate", "docdate", "documentdate", "date", "orderdate"],
        "delivery_date": ["deliverydate", "reqdate", "requireddate", "expecteddate", "duedate"],
        "line_no": ["lineno", "polineno", "seq", "line", "itemno", "no"],
        "sku": ["sku", "itemcode", "stockcode", "productcode", "partno", "partnumber"],
        "supplier_item_code": ["supplieritemcode", "vendoritemcode", "supplierpartno"],
        "description": ["description", "itemdescription", "desc", "item", "itemname", "description1"],
        "qty": ["qtyordered", "quantity", "qty", "orderqty", "orderedqty"],
        "uom": ["uom", "unit", "unitofmeasure"],
        "unit_price": ["unitprice", "price", "unitcost", "rate"],
        "currency": ["currency", "currencycode", "curcode", "cur"],
        "payment_terms": ["paymentterms", "terms", "displayterm", "creditterm", "term"],
    },
    "grn": {
        "grn_number": ["grnnumber", "grnno", "grn", "docno", "documentno", "goodsreceivedno", "receiptno"],
        "po_number": ["ponumber", "pono", "fromdocno", "podocno", "purchaseorderno", "refdocno", "transferfrom"],
        "received_at": ["receivedat", "receiveddate", "docdate", "date", "grndate"],
        "line_no": ["polineno", "lineno", "seq", "line"],
        "sku": ["sku", "itemcode", "stockcode", "productcode", "partno"],
        "qty_received": ["qtyreceived", "receivedqty", "qty", "quantity"],
        "qty_accepted": ["qtyaccepted", "acceptedqty", "accepted", "passedqty"],
        "qty_rejected": ["qtyrejected", "rejectedqty", "rejected", "failedqty"],
        "uom": ["uom", "unit"],
        "delivery_reference": ["deliveryreference", "deliveryorderno", "dono", "supplierdono", "yourref", "deliverynote"],
        "warehouse_reference": ["warehousereference", "warehouse", "location", "store"],
    },
}

REQUIRED = {"supplier": ["name"], "po": ["po_number"], "grn": ["grn_number"]}


def _lookup(kind: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for field, names in FIELDS[kind].items():
        for n in names:
            out.setdefault(n, field)  # earlier field wins when a name is listed twice
    return out


def read_rows(file_bytes: bytes, filename: str) -> list[list[str]]:
    """Every row of a CSV or .xlsx file as text cells (dates as YYYY-MM-DD)."""
    if (filename or "").lower().endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        out = []
        for r in wb.active.iter_rows(values_only=True):
            cells = []
            for v in r:
                if isinstance(v, (datetime, date)):
                    v = v.isoformat()[:10]
                cells.append("" if v is None else str(v).strip())
            out.append(cells)
        wb.close()
        return out
    text = file_bytes.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]


def normalise(file_bytes: bytes, filename: str, kind: str) -> dict[str, Any]:
    """Rows keyed by canonical field names, plus which columns were recognised and ignored.

    The header is the first of the top 15 rows that names a required field and at least one other.
    """
    rows = read_rows(file_bytes, filename)
    lookup = _lookup(kind)
    header_idx = None
    for i, r in enumerate(rows[:15]):
        fields = {lookup.get(canon(c)) for c in r} - {None}
        if all(f in fields for f in REQUIRED[kind]) and len(fields) >= 2:
            header_idx = i
            break
    if header_idx is None:
        return {"rows": [], "recognised": {}, "ignored": [], "header_row": None,
                "error": f"No header row found: a column for {', '.join(REQUIRED[kind])} is needed"}
    header = rows[header_idx]
    mapping: dict[int, str] = {}
    recognised: dict[str, str] = {}
    ignored: list[str] = []
    for j, h in enumerate(header):
        f = lookup.get(canon(h))
        if f and f not in recognised:
            mapping[j] = f
            recognised[f] = h
        elif str(h).strip():
            ignored.append(str(h).strip())
    out = []
    for r in rows[header_idx + 1:]:
        if not any(c.strip() for c in r):
            continue
        rec = {f: (r[j].strip() if j < len(r) else "") for j, f in mapping.items()}
        # report footers ("Total", "Grand Total") carry no key field
        if not any(rec.get(f) for f in REQUIRED[kind]):
            continue
        rec["_row"] = header_idx + 2 + len(out)
        out.append(rec)
    return {"rows": out, "recognised": recognised, "ignored": ignored, "header_row": header_idx + 1}


def parse_number(text: Any) -> Optional[Decimal]:
    """'1,234.50' -> 1234.50; '1.234,50' -> 1234.50; '(12.00)' -> -12.00; 'RM 99' -> 99; '' -> None."""
    s = str(text or "").strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^0-9.,\-]", "", s)
    if "," in s and ("." not in s or s.rfind(",") > s.rfind(".")):
        # comma is the decimal mark when it comes last ("1.234,50") or ends with 1-2 digits ("12,5")
        if "." in s or re.search(r",\d{1,2}$", s):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    else:
        s = s.replace(",", "")
    if s in ("", "-", ".", "-."):
        return None
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def parse_date(text: Any) -> Optional[date]:
    """ISO, or day-first like Malaysian exports (31/12/2026, 31-12-2026, 31.12.2026); month-first only when
    the day-first reading is impossible (12/31/2026)."""
    s = str(text or "").strip()
    if not s:
        return None
    s = s.split(" ")[0].split("T")[0]
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        if y < 100:
            y += 2000
        for d, mo in ((a, b), (b, a)):
            try:
                return date(y, mo, d)
            except ValueError:
                continue
    return None
