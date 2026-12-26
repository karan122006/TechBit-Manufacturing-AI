"""Accounting system connectors and Excel/CSV import-export.

Connectors:
  - TallyConnector: Tally Prime XML voucher export (and optional HTTP push to Tally server)
  - AutoCountConnector: AutoCount CSV export (Suppliers, POs, Purchase Invoices)
  - SQLAccountConnector: SQL Account CSV export

All exports are files first — customers can import into their existing software without
replacing it. Direct server push is optional and only runs when explicitly configured.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from xml.sax.saxutils import escape
from uuid import UUID

from openpyxl import Workbook, load_workbook
from sqlalchemy.orm import Session

from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine
from app.models.invoice import Invoice, InvoiceLine
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.supplier import Supplier
from app.services.import_columns import normalise, parse_date, parse_number
from app.services.purchase_order import create_purchase_order


# ---------------------------------------------------------------------------
# Generic Tabular Reader (supports CSV and XLSX)
# ---------------------------------------------------------------------------


def read_tabular_file(file_bytes: bytes, filename: str) -> list[dict[str, str]]:
    """Read CSV or Excel (.xlsx) into list of row dicts keyed by header."""
    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        sheet = wb.active
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
        out = []
        for r in rows[1:]:
            if all(v is None or str(v).strip() == "" for v in r):
                continue
            row_dict = {}
            for i, h in enumerate(headers):
                val = r[i] if i < len(r) else None
                if isinstance(val, (datetime, date)):
                    val = val.isoformat()[:10]
                row_dict[h] = "" if val is None else str(val).strip()
            out.append(row_dict)
        wb.close()
        return out

    # CSV
    text = file_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in reader]


def to_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for r in rows:
        writer.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append([v for v in r])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Imports (Suppliers, POs, GRNs) — from CSV/Excel
# ---------------------------------------------------------------------------


def _report(norm: dict[str, Any], **counts: Any) -> dict[str, Any]:
    return {**counts, "columns_recognised": norm.get("recognised", {}), "columns_ignored": norm.get("ignored", []),
            "header_row": norm.get("header_row")}


def _find_supplier(db: Session, org_id: UUID, code: str = "", name: str = "", supplier_id: str = "") -> Optional[Supplier]:
    q = db.query(Supplier).filter(Supplier.org_id == org_id)
    if supplier_id:
        try:
            hit = q.filter(Supplier.id == UUID(supplier_id)).first()
            if hit:
                return hit
        except ValueError:
            pass
    if code:
        hit = q.filter(Supplier.accounting_code == code.strip()).first()
        if hit:
            return hit
    if name:
        return q.filter(Supplier.display_name.ilike(name.strip())).first()
    return None


def import_suppliers_from_tabular(
    db: Session, org_id: UUID, file_bytes: bytes, filename: str, actor_id: Optional[UUID] = None
) -> dict[str, Any]:
    """Import suppliers (creditors) from CSV/Excel, including AutoCount and SQL Account exports.

    Matched by accounting code, then by name; existing suppliers get missing details filled in.
    """
    norm = normalise(file_bytes, filename, "supplier")
    if norm.get("error"):
        return _report(norm, created=0, updated=0, errors=[norm["error"]])
    created = updated = 0
    errors: list[str] = []
    for row in norm["rows"]:
        name = row.get("name", "").strip()
        code = row.get("code", "").strip()
        if not name:
            errors.append(f"Row {row['_row']}: missing supplier name")
            continue
        sup = _find_supplier(db, org_id, code=code, name=name)
        bank = re.sub(r"\D", "", row.get("bank_last4", ""))[-4:] or None
        details = {
            "accounting_code": code or None, "legal_name": row.get("legal_name") or None,
            "tax_id": row.get("tax_id") or None, "sst_number": row.get("sst_number") or None,
            "contact_email": row.get("email") or None, "bank_last4": bank,
        }
        if sup:
            for k, v in details.items():
                if v and k != "bank_last4":  # bank details change only through the supplier screen
                    setattr(sup, k, v)
            updated += 1
        else:
            db.add(Supplier(org_id=org_id, display_name=name, is_active=True, **details))
            created += 1
    db.commit()
    return _report(norm, created=created, updated=updated, errors=errors)


def import_pos_from_tabular(
    db: Session, org_id: UUID, file_bytes: bytes, filename: str, actor_id: Optional[UUID] = None
) -> dict[str, Any]:
    """Import purchase orders from CSV/Excel, including AutoCount and SQL Account PO exports.

    One row per PO line; rows with the same PO number become one PO. A PO number that already exists
    is skipped (imports can be repeated). The supplier is found by accounting code, then name, and
    created when it does not exist yet.
    """
    norm = normalise(file_bytes, filename, "po")
    if norm.get("error"):
        return _report(norm, pos_created=0, errors=[norm["error"]])
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in norm["rows"]:
        grouped.setdefault(row["po_number"].strip(), []).append(row)

    errors: list[str] = []
    pos_created = skipped = 0
    for po_num, prows in grouped.items():
        if db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == po_num).first():
            skipped += 1
            continue
        first = prows[0]
        code, name = first.get("supplier_code", "").strip(), first.get("supplier_name", "").strip()
        supplier = _find_supplier(db, org_id, code=code, name=name, supplier_id=first.get("supplier_id", ""))
        if not supplier and (name or code):
            supplier = Supplier(org_id=org_id, display_name=name or code, accounting_code=code or None, is_active=True)
            db.add(supplier)
            db.flush()
        if not supplier:
            errors.append(f"PO {po_num}: no supplier code or name")
            continue

        lines = []
        total = Decimal("0")
        bad = False
        for n, pr in enumerate(prows, start=1):
            qty, price = parse_number(pr.get("qty")), parse_number(pr.get("unit_price"))
            if qty is None or price is None:
                errors.append(f"PO {po_num} row {pr['_row']}: quantity or unit price missing")
                bad = True
                continue
            amount = (qty * price).quantize(Decimal("0.01"))
            total += amount
            ln = parse_number(pr.get("line_no"))
            lines.append({
                "line_no": int(ln) if ln is not None and ln == ln.to_integral() and ln > 0 else n,
                "description": pr.get("description") or pr.get("sku") or "Item",
                "sku": pr.get("sku") or None,
                "supplier_item_code": pr.get("supplier_item_code") or None,
                "qty_ordered": float(qty),
                "uom": (pr.get("uom") or "pieces").lower(),
                "unit_price": float(price),
                "amount": float(amount),
            })
        if not lines or bad:
            errors.append(f"PO {po_num}: not imported (fix the lines above and import again)")
            continue
        if len({l["line_no"] for l in lines}) != len(lines):
            for n, l in enumerate(lines, start=1):
                l["line_no"] = n

        create_purchase_order(
            db=db, org_id=org_id, supplier_id=supplier.id, po_number=po_num,
            ordered_at=parse_date(first.get("ordered_at")) or date.today(),
            currency=(first.get("currency") or "MYR").upper()[:3],
            total_amount=float(total),
            delivery_date=parse_date(first.get("delivery_date")),
            payment_terms=first.get("payment_terms") or None,
            actor_id=actor_id, lines=lines,
        )
        pos_created += 1
    return _report(norm, pos_created=pos_created, skipped_existing=skipped, errors=errors)


# ---------------------------------------------------------------------------
# Exports — Generic CSV/Excel registers
# ---------------------------------------------------------------------------


def export_suppliers(db: Session, org_id: UUID) -> tuple[list[str], list[list[Any]]]:
    sups = db.query(Supplier).filter(Supplier.org_id == org_id).all()
    headers = ["name", "code", "tax_id", "sst_number", "contact_email", "bank_last4", "is_active"]
    rows = [[s.display_name, s.accounting_code, s.tax_id, s.sst_number, s.contact_email, s.bank_last4, s.is_active] for s in sups]
    return headers, rows


def export_pos(db: Session, org_id: UUID) -> tuple[list[str], list[list[Any]]]:
    pos = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id).all()
    headers = ["po_number", "supplier_name", "ordered_at", "status", "description", "qty_ordered", "uom", "unit_price", "amount", "currency"]
    rows = []
    for po in pos:
        sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).first()
        sup_name = sup.display_name if sup else ""
        for ln in po.lines:
            rows.append([
                po.po_number, sup_name, po.ordered_at.isoformat() if po.ordered_at else "",
                po.status, ln.description, ln.qty_ordered, ln.uom, ln.unit_price, ln.amount, po.currency,
            ])
    return headers, rows


def export_invoices(db: Session, org_id: UUID) -> tuple[list[str], list[list[Any]]]:
    invs = db.query(Invoice).filter(Invoice.org_id == org_id).all()
    headers = ["invoice_number", "supplier_name", "invoice_date", "due_date", "subtotal", "tax", "total", "currency", "status"]
    rows = []
    for inv in invs:
        sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
        rows.append([
            inv.invoice_number, sup.display_name if sup else "",
            inv.invoice_date.isoformat() if inv.invoice_date else "",
            inv.due_date.isoformat() if inv.due_date else "",
            inv.subtotal, inv.tax, inv.total, inv.currency, inv.status,
        ])
    return headers, rows


# ---------------------------------------------------------------------------
# Tally Connector (Tally Prime XML voucher format)
# ---------------------------------------------------------------------------


class TallyConnector:
    """Export purchase invoices as Tally-compatible XML for import into Tally Prime.

    Does not execute anything automatically — produces XML payload the customer imports.
    """

    name = "tally"

    def export_purchase_vouchers(self, db: Session, org_id: UUID, company_name: str) -> bytes:
        invs = db.query(Invoice).filter(Invoice.org_id == org_id).all()
        messages = []
        for inv in invs:
            if not inv.invoice_number:
                continue
            sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
            ledger_party = escape(sup.display_name) if sup else "Sundry Creditor"
            d_str = inv.invoice_date.strftime("%Y%m%d") if inv.invoice_date else date.today().strftime("%Y%m%d")
            total = inv.total or Decimal("0")
            amt_abs = abs(total)
            messages.append(f"""
      <TALLYMESSAGE xmlns:UDF="TallyUDF">
        <VOUCHER VCHTYPE="Purchase" ACTION="Create">
          <DATE>{d_str}</DATE>
          <VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>
          <VOUCHERNUMBER>{escape(inv.invoice_number)}</VOUCHERNUMBER>
          <PARTYLEDGERNAME>{ledger_party}</PARTYLEDGERNAME>
          <PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>{ledger_party}</LEDGERNAME>
            <ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
            <AMOUNT>{amt_abs:.2f}</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Purchase Account</LEDGERNAME>
            <ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
            <AMOUNT>-{amt_abs:.2f}</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>""")

        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<ENVELOPE>
  <HEADER>
    <TALLYREQUEST>Import Data</TALLYREQUEST>
  </HEADER>
  <BODY>
    <IMPORTDATA>
      <REQUESTDESC>
        <REPORTNAME>Vouchers</REPORTNAME>
        <STATICVARIABLES>
          <SVCURRENTCOMPANY>{escape(company_name)}</SVCURRENTCOMPANY>
        </STATICVARIABLES>
      </REQUESTDESC>
      <REQUESTDATA>{''.join(messages)}
      </REQUESTDATA>
    </IMPORTDATA>
  </BODY>
</ENVELOPE>"""
        return xml.encode("utf-8")


# ---------------------------------------------------------------------------
# AutoCount & SQL Account CSV connectors (Purchase Invoice / Purchase Order import formats)
# ---------------------------------------------------------------------------


# Only invoices a person approved go into the accounting software; the rest are still being checked.
POSTABLE_STATUSES = ("approved", "scheduled_for_payment", "partially_paid", "paid", "overdue")


def _postable_invoices(db: Session, org_id: UUID) -> list[Invoice]:
    return (
        db.query(Invoice)
        .filter(Invoice.org_id == org_id, Invoice.status.in_(POSTABLE_STATUSES))
        .order_by(Invoice.invoice_date)
        .all()
    )


def _creditor_code(sup: Optional[Supplier], fallback: str = "") -> str:
    """The supplier's code in the accounting software; old records without one fall back as before."""
    if sup is None:
        return fallback
    return sup.accounting_code or (sup.tax_id or fallback or sup.display_name)[:15]


class AutoCountConnector:
    """AutoCount Accounting purchase invoice CSV export."""

    name = "autocount"

    def export_purchase_invoices_csv(self, db: Session, org_id: UUID) -> bytes:
        invs = _postable_invoices(db, org_id)
        headers = ["DocNo", "DocDate", "SupplierCode", "SupplierName", "CurrencyCode", "NetTotal", "TaxAmount", "Total", "Description"]
        rows = []
        for inv in invs:
            sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
            rows.append([
                inv.invoice_number,
                inv.invoice_date.isoformat() if inv.invoice_date else date.today().isoformat(),
                _creditor_code(sup),
                sup.display_name if sup else "",
                inv.currency or "MYR",
                inv.subtotal if inv.subtotal is not None else (inv.total or 0),
                inv.tax or 0,
                inv.total or 0,
                f"Imported from TechBit — {inv.invoice_number}",
            ])
        return to_csv_bytes(headers, rows)

    def export_suppliers_csv(self, db: Session, org_id: UUID) -> bytes:
        sups = db.query(Supplier).filter(Supplier.org_id == org_id).all()
        headers = ["SupplierCode", "Name", "TaxRegistrationNo", "EmailAddress"]
        rows = [[s.accounting_code or (s.tax_id or s.display_name[:10])[:20], s.display_name, s.tax_id or "", s.contact_email or ""] for s in sups]
        return to_csv_bytes(headers, rows)


class SQLAccountConnector:
    """SQL Account purchase invoice CSV export."""

    name = "sqlaccount"

    def export_purchase_invoices_csv(self, db: Session, org_id: UUID) -> bytes:
        invs = _postable_invoices(db, org_id)
        headers = ["InvoiceNo", "InvoiceDate", "CreditorCode", "CreditorName", "CurrCode", "SubTotal", "GSTAmount", "Total", "Memo"]
        rows = []
        for inv in invs:
            sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
            rows.append([
                inv.invoice_number,
                inv.invoice_date.isoformat() if inv.invoice_date else date.today().isoformat(),
                _creditor_code(sup, "SUPP"),
                sup.display_name if sup else "",
                inv.currency or "MYR",
                inv.subtotal if inv.subtotal is not None else (inv.total or 0),
                inv.tax or 0,
                inv.total or 0,
                f"TechBit sync {inv.invoice_number}",
            ])
        return to_csv_bytes(headers, rows)


def import_grns_from_tabular(
    db: Session, org_id: UUID, file_bytes: bytes, filename: str, actor_id: Optional[UUID] = None
) -> dict[str, Any]:
    """Import goods receipts (GRNs) with their inspection results from CSV/Excel.

    Includes AutoCount and SQL Account goods-received exports, where the PO number is in the
    "transferred from" column. Lines link to PO lines by line number, then item code; a line that
    cannot be linked is reported, never guessed.
    """
    from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
    from app.services.audit import create_audit_entry, get_last_audit_hash

    norm = normalise(file_bytes, filename, "grn")
    if norm.get("error"):
        return _report(norm, grns_created=0, errors=[norm["error"]])
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in norm["rows"]:
        grouped.setdefault(row["grn_number"].strip(), []).append(row)

    errors: list[str] = []
    created = skipped = 0
    for grn_no, grows in grouped.items():
        if db.query(GoodsReceipt).filter(GoodsReceipt.org_id == org_id, GoodsReceipt.grn_number == grn_no).first():
            skipped += 1
            continue
        first = grows[0]
        po_no = first.get("po_number", "").strip()
        po = db.query(PurchaseOrder).filter(PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == po_no).first() if po_no else None
        if not po:
            errors.append(f"GRN {grn_no}: PO {po_no or '(none given)'} not found; import the PO first")
            continue

        links = []
        for gr in grows:
            po_line = None
            ln = parse_number(gr.get("line_no"))
            if ln is not None and ln == ln.to_integral():
                po_line = next((l for l in po.lines if l.line_no == int(ln)), None)
            if not po_line and gr.get("sku"):
                po_line = next((l for l in po.lines if (l.sku or "").lower() == gr["sku"].strip().lower()), None)
            if not po_line and len(po.lines) == 1:
                po_line = po.lines[0]
            if not po_line:
                errors.append(f"GRN {grn_no} row {gr['_row']}: cannot tell which PO line this is (give the line number or item code)")
                continue
            qty_rec = parse_number(gr.get("qty_received"))
            if qty_rec is None:
                errors.append(f"GRN {grn_no} row {gr['_row']}: quantity received missing")
                continue
            qty_rej = parse_number(gr.get("qty_rejected")) or Decimal("0")
            qty_acc = parse_number(gr.get("qty_accepted"))
            if qty_acc is None:
                qty_acc = qty_rec - qty_rej
            links.append((gr, po_line, qty_rec, qty_acc, qty_rej))
        if not links:
            continue

        rec_date = parse_date(first.get("received_at"))
        rec_at = datetime(rec_date.year, rec_date.month, rec_date.day, tzinfo=timezone.utc) if rec_date else datetime.now(timezone.utc)
        grn = GoodsReceipt(
            org_id=org_id, po_id=po.id, grn_number=grn_no, received_at=rec_at,
            delivery_reference=first.get("delivery_reference") or None,
            warehouse_reference=first.get("warehouse_reference") or None,
            source="import",
        )
        db.add(grn)
        db.flush()
        for gr, po_line, qty_rec, qty_acc, qty_rej in links:
            grn_line = GoodsReceiptLine(grn_id=grn.id, po_line_id=po_line.id, qty_received=float(qty_rec),
                                        uom=(gr.get("uom") or po_line.uom or "pieces"))
            db.add(grn_line)
            db.flush()
            db.add(QualityInspection(
                grn_line_id=grn_line.id, qty_inspected=float(qty_rec), qty_accepted=float(qty_acc),
                qty_rejected=float(qty_rej), qty_pending=float(max(qty_rec - qty_acc - qty_rej, Decimal("0"))),
                inspection_date=rec_at.date(), inspected_by=actor_id, notes="Imported from spreadsheet",
            ))
        create_audit_entry(
            db=db, org_id=org_id, actor_type="user", actor_id=str(actor_id) if actor_id else "system",
            action="grn.imported", entity_type="goods_receipt", entity_id=str(grn.id),
            before=None, after={"grn_number": grn_no, "po_id": str(po.id), "lines": len(links)},
            reason="GRN imported from spreadsheet", prev_hash=get_last_audit_hash(db, org_id), hash_value="",
        )
        created += 1

    db.commit()
    return _report(norm, grns_created=created, skipped_existing=skipped, errors=errors)
