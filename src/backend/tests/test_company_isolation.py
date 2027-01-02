"""One company can never read or change another company's records, through any route.

Company A gets a full set of records (supplier, PO, goods receipt, invoice with lines, match
result, exception, payment, custom field, batch job). A user of company B then calls EVERY route
in the API that takes an id, with A's ids. No call may succeed. Every list route called by B must
not mention any of A's ids. New routes are covered automatically: if one takes an id this test
cannot fill, the test fails and asks for it to be added.
"""
from __future__ import annotations

import io
import re
from uuid import UUID

from reportlab.pdfgen import canvas

from app.main import app
from app.models.exceptions import ExceptionRecord
from app.models.extraction import CustomFieldDefinition
from app.models.goods_receipt import GoodsReceipt, GoodsReceiptLine
from app.models.invoice import Document, Invoice, InvoiceLine
from app.models.matching import MatchResult
from app.models.purchase_order import PurchaseOrder
from app.models.supplier import Supplier
from app.models.user import UserMembership
from tests.test_payment_decision import _partial_delivery
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _first(db, model, org_id, **extra):
    q = db.query(model)
    if hasattr(model, "org_id"):
        q = q.filter(model.org_id == org_id)
    for k, v in extra.items():
        q = q.filter(getattr(model, k) == v)
    row = q.first()
    assert row is not None, f"setup made no {model.__name__} for company A"
    return str(row.id)


def _company_a(client, S, headers, org_id):
    org_id = UUID(str(org_id))
    inv_id = _partial_delivery(client, S, headers)
    client.post(f"/api/v1/matching/invoices/{inv_id}/match", headers=headers)
    client.post("/api/v1/custom-fields", json={"name": "cost_centre", "label": "Cost centre", "type": "text"}, headers=headers)
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(40, 790, "Invoice No: INV-ISO-2")
    c.save()
    client.post("/api/v1/documents/batch-upload", files=[("files", ("b.pdf", buf.getvalue(), "application/pdf"))], headers=headers)
    with S() as db:
        from app.models.batch_job import BatchJob

        grn = db.query(GoodsReceipt).filter(GoodsReceipt.org_id == org_id).first()
        ids = {
            "invoice_id": inv_id,
            "org_id": str(org_id),
            "user_id": str(db.query(UserMembership).filter(UserMembership.org_id == org_id).first().user_id),
            "supplier_id": _first(db, Supplier, org_id),
            "po_id": _first(db, PurchaseOrder, org_id),
            "grn_id": str(grn.id),
            "grn_line_id": str(db.query(GoodsReceiptLine).filter(GoodsReceiptLine.grn_id == grn.id).first().id),
            "document_id": _first(db, Document, org_id),
            "line_id": str(db.query(InvoiceLine).filter(InvoiceLine.invoice_id == UUID(inv_id)).first().id),
            "exception_id": _first(db, ExceptionRecord, org_id),
            "field_id": _first(db, CustomFieldDefinition, org_id),
            "job_id": _first(db, BatchJob, org_id),
            "field_name": "total",
        }
        mr = db.query(MatchResult).filter(MatchResult.invoice_id == UUID(inv_id)).first()
        assert mr is not None, "setup made no match result"
        ids["match_result_id"] = str(mr.id)
    return ids


def _routes():
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            yield method.upper(), path


def test_company_b_cannot_reach_company_a_records(env):  # noqa: F811
    client, S, _ = env
    a_headers, a_org, _ = _admin_setup(client, S)
    ids = _company_a(client, S, a_headers, a_org)
    b_headers, _, _ = _admin_setup(client, S)  # B is an admin of its own company: the strongest outsider

    leaks, unfilled = [], []
    for method, path in _routes():
        params = re.findall(r"\{(\w+)", path)
        if not params or params == ["provider"]:  # sign-in with Google/Microsoft: public, names no company's record
            continue
        if any(p not in ids for p in params):
            unfilled.append(f"{method} {path}")
            continue
        url = re.sub(r"\{(\w+)[^}]*\}", lambda m: ids[m.group(1)], path)
        r = client.request(method, url, headers=b_headers, json={})
        # 403/404: refused. 400/422: rejected before touching data (no body, or a value check).
        if r.status_code < 400 or r.status_code >= 500:
            leaks.append(f"{method} {path} -> {r.status_code} {r.text[:120]}")
        elif r.status_code in (400, 422):
            # a validation answer must not echo any of A's data
            assert ids["invoice_id"] not in r.text or path.count("invoice_id"), (method, path, r.text[:200])
    assert not unfilled, f"routes with ids this test cannot fill yet (add them to _company_a): {unfilled}"
    assert not leaks, "company B reached company A's records:\n" + "\n".join(leaks)


def test_company_b_lists_show_nothing_of_company_a(env):  # noqa: F811
    client, S, _ = env
    a_headers, a_org, _ = _admin_setup(client, S)
    ids = _company_a(client, S, a_headers, a_org)
    b_headers, _, _ = _admin_setup(client, S)
    secret = {v for k, v in ids.items() if k.endswith("_id") and k not in ("field_name",)}
    leaks = []
    for method, path in _routes():
        if method != "GET" or "{" in path:
            continue
        r = client.get(path, headers=b_headers)
        if r.status_code != 200:
            continue
        found = sorted(k for k, v in ids.items() if k.endswith("_id") and v in r.text)
        if found:
            leaks.append(f"GET {path} shows company A's {found}")
    assert secret and not leaks, "\n".join(leaks)


def test_a_member_cannot_raise_their_own_role(env):  # noqa: F811
    client, S, _ = env
    admin_headers, org_id, _ = _admin_setup(client, S)
    r = client.post("/api/v1/users/", json={"email": "clerk@iso.my", "full_name": "Clerk", "password": "pass12345", "role": "clerk"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    clerk_id = r.json()["id"]
    tok = client.post("/api/v1/auth/login", json={"email": "clerk@iso.my", "password": "pass12345"}).json()["access_token"]
    clerk = {"Authorization": f"Bearer {tok}"}

    assert client.put(f"/api/v1/users/{clerk_id}", json={"role": "admin"}, headers=clerk).status_code == 403
    assert client.post("/api/v1/users/", json={"email": "x@iso.my", "full_name": "X", "password": "pass12345", "role": "admin"}, headers=clerk).status_code == 403
    assert client.put(f"/api/v1/orgs/{org_id}", json={"name": "Renamed"}, headers=clerk).status_code == 403
    # a clerk creating a second company to become admin there is refused (one company per account)
    assert client.post("/api/v1/orgs/", json={"slug": "clerk-co", "name": "Clerk Co"}, headers=clerk).status_code == 409
    # own name is fine
    assert client.put(f"/api/v1/users/{clerk_id}", json={"full_name": "Clerk Two"}, headers=clerk).status_code == 200


def test_last_admin_cannot_be_removed(env):  # noqa: F811
    client, S, _ = env
    admin_headers, _, email = _admin_setup(client, S)
    me = client.get("/api/v1/auth/me", headers=admin_headers).json()["id"]
    r = client.put(f"/api/v1/users/{me}", json={"role": "clerk"}, headers=admin_headers)
    assert r.status_code == 400 and "at least one admin" in r.text


def test_match_line_results_work_for_the_owner(env):  # noqa: F811
    """The route used to crash for everyone (joined a relationship that does not exist)."""
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    ids = _company_a(client, S, headers, org_id)
    r = client.get(f"/api/v1/matching/match-line-results/{ids['match_result_id']}", headers=headers)
    assert r.status_code == 200, r.text
