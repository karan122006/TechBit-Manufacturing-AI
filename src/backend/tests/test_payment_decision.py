"""Review decision: claimed vs known vs payable, the recommended decision, and carrying it out."""
import io
from decimal import Decimal

from reportlab.pdfgen import canvas

from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _partial_delivery(client, S, headers):
    sup_id = client.post("/api/v1/suppliers/", json={"display_name": "Berjaya Parts Sdn Bhd"}, headers=headers).json()["id"]
    po = client.post("/api/v1/purchase-orders/", json={
        "supplier_id": sup_id, "po_number": "PO-DEC-1", "ordered_at": "2026-12-01", "total_amount": 10000,
        "lines": [{"line_no": 1, "description": "Brake pads", "qty_ordered": 1000, "uom": "pieces", "unit_price": 10, "amount": 10000}],
    }, headers=headers).json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/issue", headers=headers)
    grn = client.post("/api/v1/goods-receipts/", json={
        "po_id": po["id"], "grn_number": "GRN-DEC-1", "received_at": "2026-12-02T08:00:00",
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty_received": 700, "uom": "pieces"}],
    }, headers=headers).json()
    client.post(f"/api/v1/goods-receipts/{grn['id']}/quality-inspections", json={
        "grn_line_id": grn["lines"][0]["id"], "qty_inspected": 700, "qty_accepted": 600, "qty_rejected": 100, "qty_pending": 0,
    }, headers=headers)
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for y, t in ((790, "Berjaya Parts Sdn Bhd"), (770, "Invoice No: INV-DEC-1"), (730, "PO No: PO-DEC-1"),
                 (700, "Brake pads 1000 pieces 10.00 10000.00"), (670, "Total: RM 10000.00")):
        c.drawString(40, y, t)
    c.save()
    r = client.post("/api/v1/documents/upload-and-process", files={"file": ("dec.pdf", buf.getvalue(), "application/pdf")},
                    data={"invoice_number": "INV-DEC-1", "total": 10000.0, "po_id": po["id"], "qty": 1000, "unit_price": 10.0},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["invoice"]["id"]


def _confirm_all_fields(client, headers, inv_id):
    d = client.get(f"/api/v1/invoices/{inv_id}/decision", headers=headers).json()
    for f in d["uncertain_fields"]:
        client.put(f"/api/v1/invoices/{inv_id}/fields/{f['field']}?value={f['value']}", headers=headers)
    # resolve non-match control exceptions raised by the thin test document (not what this test is about)
    for e in client.get(f"/api/v1/invoices/{inv_id}/decision", headers=headers).json()["open_exceptions"]:
        if e["type"] not in ("qty_mismatch", "price_mismatch"):
            client.post(f"/api/v1/exceptions/{e['id']}/actions", json={"action": "approve", "comment": "test setup"}, headers=headers)


def test_partial_delivery_recommends_paying_the_accepted_part(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    inv_id = _partial_delivery(client, S, headers)
    _confirm_all_fields(client, headers, inv_id)
    d = client.get(f"/api/v1/invoices/{inv_id}/decision", headers=headers).json()

    line = d["lines"][0]
    assert line["invoice"]["qty"].startswith("1000") and line["po"]["qty"].startswith("1000")
    assert Decimal(line["received"]["accepted_qty"]) == Decimal("600")
    assert Decimal(line["payable"]["amount"]) == Decimal("6000.00") and Decimal(line["payable"]["hold"]) == Decimal("4000.00")
    rec = d["recommendation"]
    assert rec["kind"] == "pay_part", rec
    assert Decimal(rec["pay_amount"]) == Decimal("6000.00") and Decimal(rec["hold_amount"]) == Decimal("4000.00")
    assert next(c for c in d["checks"] if c["key"] == "quantity")["ok"] is False


def test_approve_partial_approves_the_payable_amount_and_caps_payment(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    inv_id = _partial_delivery(client, S, headers)
    _confirm_all_fields(client, headers, inv_id)
    r = client.post(f"/api/v1/invoices/{inv_id}/decision", json={"action": "approve_partial"}, headers=headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["invoice"]["status"] == "approved", d["recommendation"]
    assert d["recommendation"]["kind"] == "approved" and "RM 6,000.00" in d["recommendation"]["headline"]
    over = client.post(f"/api/v1/payments?invoice_id={inv_id}&amount=10000&currency=MYR", headers=headers)
    assert over.status_code == 400 and "held back" in over.text


def test_dashboard_overview_shows_queue_and_protection(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    inv_id = _partial_delivery(client, S, headers)
    o = client.get("/api/v1/dashboard/overview", headers=headers).json()
    assert o["needs_decision"]["count"] >= 1 and any(i["id"] == inv_id for i in o["needs_decision"]["items"])
    assert any(c["label"] == "Billed more than received" for c in o["caught"])
    _confirm_all_fields(client, headers, inv_id)
    client.post(f"/api/v1/invoices/{inv_id}/decision", json={"action": "approve_partial"}, headers=headers)
    o = client.get("/api/v1/dashboard/overview", headers=headers).json()
    assert Decimal(o["protected"]["held_back"]) == Decimal("4000.00")
    assert o["approved_to_pay"]["count"] == 1 and Decimal(o["approved_to_pay"]["amount"]) == Decimal("6000.00")


def test_dashboard_charts_add_up_and_badges_follow_the_work(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)

    def badges():
        return {k: v["count"] for k, v in client.get("/api/v1/dashboard/notifications", headers=headers).json().items()}

    assert "invoices" not in badges() and "exceptions" not in badges()

    inv_id = _partial_delivery(client, S, headers)
    b = badges()
    assert b["invoices"] == 1 and b["exceptions"] >= 1 and b["goods-receipts"] == 1 and b["suppliers"] == 1
    assert "payments" not in b

    _confirm_all_fields(client, headers, inv_id)
    client.post(f"/api/v1/invoices/{inv_id}/decision", json={"action": "approve_partial"}, headers=headers)
    b = badges()
    assert b["payments"] == 1 and "invoices" not in b

    o = client.get("/api/v1/dashboard/overview", headers=headers).json()
    ch = o["charts"]
    assert len(ch["monthly"]) == 6 and [m["month"] for m in ch["monthly"]] == sorted(m["month"] for m in ch["monthly"])
    assert sum(s["count"] for s in ch["by_stage"]) == o["invoices_total"] == 1
    # Held money is not shown as due
    assert sum(Decimal(d["amount"]) for d in ch["due"]) == Decimal("6000.00")
    assert ch["top_suppliers"] == [{"label": "Berjaya Parts Sdn Bhd", "amount": "10000.00"}]
    assert o["records"]["open_purchase_orders"] == 1 and o["records"]["goods_receipts"] == 1

    # Another company sees only its own to-dos (its missing tax number, no email account)
    other, _, _ = _admin_setup(client, S)
    assert set(client.get("/api/v1/dashboard/notifications", headers=other).json()) == {"team", "integrations"}
