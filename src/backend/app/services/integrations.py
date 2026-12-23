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


def import_suppliers_from_tabular(
    db: Session, org_id: UUID, file_bytes: bytes, filename: str, actor_id: Optional[UUID] = None
) -> dict[str, Any]:
    """Import suppliers from CSV/Excel. Expects column 'name' or 'supplier_name'."""
    rows = read_tabular_file(file_bytes, filename)
    created = 0
    updated = 0
    errors: list[str] = []

    for idx, row in enumerate(rows, start=2):
        name = row.get("name") or row.get("supplier_name") or row.get("display_name")
        if not name:
            errors.append(f"Row {idx}: missing supplier name")
            continue

        existing = (
            db.query(Supplier)
            .filter(Supplier.org_id == org_id, Supplier.display_name.ilike(name.strip()))
            .first()
        )
        tax_id = row.get("tax_id") or row.get("sst_number") or row.get("gstin")
        email = row.get("email") or row.get("contact_email")
        bank_last4 = (row.get("bank_account_last4") or row.get("bank_last4") or "")[-4:] or None

        if existing:
            if tax_id:
                existing.tax_id = tax_id
            if email:
                existing.contact_email = email
            updated += 1
        else:
            s = Supplier(
                org_id=org_id,
                display_name=name.strip(),
                tax_id=tax_id or None,
                contact_email=email or None,
                bank_last4=bank_last4,
                is_active=True,
            )
            db.add(s)
            created += 1

    db.commit()
    return {"created": created, "updated": updated, "errors": errors}


def import_pos_from_tabular(
    db: Session, org_id: UUID, file_bytes: bytes, filename: str, actor_id: Optional[UUID] = None
) -> dict[str, Any]:
    """Import purchase orders from CSV/Excel.

    Expected columns (case-insensitive, flexible names supported):
      po_number, supplier_name (or supplier_id), ordered_at (YYYY-MM-DD),
      description, qty_ordered, uom, unit_price, [delivery_date], [currency]

    Multiple rows with the same po_number become line items of one PO.
    """
    rows = read_tabular_file(file_bytes, filename)
    grouped: dict[str, list[dict[str, str]]] = {}
    errors: list[str] = []

    for idx, row in enumerate(rows, start=2):
        po_num = row.get("po_number") or row.get("po_no") or row.get("PO Number")
        if not po_num:
            errors.append(f"Row {idx}: missing po_number")
            continue
        grouped.setdefault(po_num, []).append(row)

    pos_created = 0
    for po_num, prows in grouped.items():
        # Skip if PO number already exists in this org (idempotent import)
        existing = (
            db.query(PurchaseOrder)
            .filter(PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == po_num)
            .first()
        )
        if existing:
            continue

        first = prows[0]
        # Resolve supplier
        supplier_id_str = first.get("supplier_id")
        supplier_name = first.get("supplier_name") or first.get("supplier")
        supplier = None
        if supplier_id_str:
            try:
                supplier = db.query(Supplier).filter(Supplier.id == UUID(supplier_id_str), Supplier.org_id == org_id).first()
            except ValueError:
                pass
        if not supplier and supplier_name:
            supplier = (
                db.query(Supplier)
                .filter(Supplier.org_id == org_id, Supplier.display_name.ilike(supplier_name.strip()))
                .first()
            )
        if not supplier and supplier_name:
            # Auto-create supplier from import
            supplier = Supplier(org_id=org_id, display_name=supplier_name.strip(), is_active=True)
            db.add(supplier)
            db.flush()

        if not supplier:
            errors.append(f"PO {po_num}: supplier not found")
            continue

        ordered_at_str = first.get("ordered_at") or first.get("date") or first.get("po_date") or date.today().isoformat()
        try:
            ordered_at = date.fromisoformat(ordered_at_str[:10])
        except ValueError:
            ordered_at = date.today()

        delivery_date = None
        if first.get("delivery_date"):
            try:
                delivery_date = date.fromisoformat(first["delivery_date"][:10])
            except ValueError:
                pass

        lines = []
        total = Decimal("0")
        for pr in prows:
            try:
                qty = Decimal(str(pr.get("qty_ordered") or pr.get("quantity") or pr.get("qty") or "0"))
                price = Decimal(str(pr.get("unit_price") or pr.get("price") or "0"))
            except Exception:
                errors.append(f"PO {po_num}: invalid qty/price in line")
                continue
            amount = (qty * price).quantize(Decimal("0.01"))
            total += amount
            lines.append({
                "description": pr.get("description") or pr.get("item") or "Item",
                "sku": pr.get("sku") or None,
                "supplier_item_code": pr.get("supplier_item_code") or None,
                "qty_ordered": float(qty),
                "uom": (pr.get("uom") or "pieces").lower(),
                "unit_price": float(price),
                "amount": float(amount),
            })

        po = create_purchase_order(
            db=db,
            org_id=org_id,
            supplier_id=supplier.id,
            po_number=po_num,
            ordered_at=ordered_at,
            currency=(first.get("currency") or "MYR").upper(),
            total_amount=float(total),
            delivery_date=delivery_date,
            payment_terms=first.get("payment_terms") or None,
            actor_id=actor_id,
            lines=lines,
        )
        pos_created += 1

    return {"pos_created": pos_created, "errors": errors}


# ---------------------------------------------------------------------------
# Exports — Generic CSV/Excel registers
# ---------------------------------------------------------------------------


def export_suppliers(db: Session, org_id: UUID) -> tuple[list[str], list[list[Any]]]:
    sups = db.query(Supplier).filter(Supplier.org_id == org_id).all()
    headers = ["name", "tax_id", "contact_email", "bank_last4", "is_active"]
    rows = [[s.display_name, s.tax_id, s.contact_email, s.bank_last4, s.is_active] for s in sups]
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


class AutoCountConnector:
    """AutoCount Accounting purchase invoice CSV export."""

    name = "autocount"

    def export_purchase_invoices_csv(self, db: Session, org_id: UUID) -> bytes:
        invs = db.query(Invoice).filter(Invoice.org_id == org_id).all()
        headers = ["DocNo", "DocDate", "SupplierCode", "SupplierName", "CurrencyCode", "NetTotal", "TaxAmount", "Total", "Description"]
        rows = []
        for inv in invs:
            sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
            rows.append([
                inv.invoice_number,
                inv.invoice_date.isoformat() if inv.invoice_date else date.today().isoformat(),
                (sup.tax_id or "")[:12] if sup else "",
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
        rows = [[(s.tax_id or s.display_name[:10])[:20], s.display_name, s.tax_id or "", s.contact_email or ""] for s in sups]
        return to_csv_bytes(headers, rows)


class SQLAccountConnector:
    """SQL Account purchase invoice CSV export."""

    name = "sqlaccount"

    def export_purchase_invoices_csv(self, db: Session, org_id: UUID) -> bytes:
        invs = db.query(Invoice).filter(Invoice.org_id == org_id).all()
        headers = ["InvoiceNo", "InvoiceDate", "CreditorCode", "CreditorName", "CurrCode", "SubTotal", "GSTAmount", "Total", "Memo"]
        rows = []
        for inv in invs:
            sup = db.query(Supplier).filter(Supplier.id == inv.supplier_id).first() if inv.supplier_id else None
            rows.append([
                inv.invoice_number,
                inv.invoice_date.isoformat() if inv.invoice_date else date.today().isoformat(),
                (sup.tax_id or "SUPP")[:15] if sup else "SUPP",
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
    """Import goods receipts from CSV/Excel into GRNs + quality inspections."""
    from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine, QualityInspection
    from app.services.audit import create_audit_entry, get_last_audit_hash

    rows = read_tabular_file(file_bytes, filename)
    grouped: dict[str, list[dict[str, str]]] = {}
    errors: list[str] = []

    for idx, row in enumerate(rows, start=2):
        grn_no = row.get("grn_number") or row.get("grn_no") or row.get("grn")
        if not grn_no:
            errors.append(f"Row {idx}: missing grn_number")
            continue
        grouped.setdefault(grn_no, []).append(row)

    created = 0
    for grn_no, grows in grouped.items():
        existing = db.query(GoodsReceipt).filter(
            GoodsReceipt.org_id == org_id, GoodsReceipt.grn_number == grn_no
        ).first()
        if existing:
            continue

        first = grows[0]
        po_no = first.get("po_number") or first.get("po_no")
        po = db.query(PurchaseOrder).filter(
            PurchaseOrder.org_id == org_id, PurchaseOrder.po_number == po_no
        ).first() if po_no else None
        if not po:
            errors.append(f"GRN {grn_no}: PO {po_no} not found")
            continue

        rec_at_str = first.get("received_at") or ""
        try:
            rec_at = datetime.fromisoformat(rec_at_str) if rec_at_str else datetime.now(timezone.utc)
        except ValueError:
            rec_at = datetime.now(timezone.utc)

        grn = GoodsReceipt(
            org_id=org_id, po_id=po.id, grn_number=grn_no, received_at=rec_at,
            delivery_reference=first.get("delivery_reference") or None,
            warehouse_reference=first.get("warehouse_reference") or None,
            source="import",
        )
        db.add(grn)
        db.flush()

        for gr in grows:
            po_line = None
            pl_no = gr.get("po_line_no") or gr.get("line_no")
            if pl_no and str(pl_no).isdigit():
                po_line = next((l for l in po.lines if l.line_no == int(pl_no)), None)
            if not po_line and gr.get("sku"):
                po_line = next((l for l in po.lines if (l.sku or "").lower() == gr["sku"].lower()), None)
            if not po_line and po.lines:
                po_line = po.lines[0]
            if not po_line:
                errors.append(f"GRN {grn_no}: no PO line to link")
                continue

            try:
                qty_rec = Decimal(str(gr.get("qty_received") or gr.get("qty") or "0"))
                qty_acc = Decimal(str(gr.get("qty_accepted") or gr.get("accepted") or str(qty_rec)))
                qty_rej = Decimal(str(gr.get("qty_rejected") or gr.get("rejected") or "0"))
            except Exception:
                errors.append(f"GRN {grn_no}: invalid quantity")
                continue

            qty_pend = max(qty_rec - qty_acc - qty_rej, Decimal("0"))
            grn_line = GoodsReceiptLine(
                grn_id=grn.id, po_line_id=po_line.id,
                qty_received=float(qty_rec), uom=(gr.get("uom") or po_line.uom or "pieces"),
            )
            db.add(grn_line)
            db.flush()

            insp = QualityInspection(
                grn_line_id=grn_line.id,
                qty_inspected=float(qty_rec),
                qty_accepted=float(qty_acc),
                qty_rejected=float(qty_rej),
                qty_pending=float(qty_pend),
                inspection_date=rec_at.date(),
                inspected_by=actor_id,
                notes="Imported from spreadsheet",
            )
            db.add(insp)

        prev_hash = get_last_audit_hash(db, org_id)
        create_audit_entry(
            db=db, org_id=org_id, actor_type="user", actor_id=str(actor_id) if actor_id else "system",
            action="grn.imported", entity_type="goods_receipt", entity_id=str(grn.id),
            before=None, after={"grn_number": grn_no, "po_id": str(po.id), "lines": len(grows)},
            reason="GRN imported from spreadsheet", prev_hash=prev_hash, hash_value="",
        )
        created += 1

    db.commit()
    return {"grns_created": created, "errors": errors}
