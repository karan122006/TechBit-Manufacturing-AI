"""MyInvois: look up the e-invoice behind an invoice, compare it, and reject it within 72 hours."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

import app.api.documents as documents_api
from app.models.invoice import Invoice
from app.models.org import Organization
from app.models.supplier import Supplier
from app.services.myinvois import MyInvoisClient, MyInvoisError
from tests.test_payment_decision import _partial_delivery
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)

UID = "F9D425P6DS7D8IU8OSOHE8NTAU0CBEQS"


class FakeMyInvois:
    """Answers like the MyInvois sandbox for one document."""

    def __init__(self, validated: datetime, total="10000.00", issuer_tin="C2584563200", receiver="C1111111111",
                 internal_id="INV-DEC-1", status="Valid"):
        self.calls: list[tuple[str, str, dict, dict | None]] = []
        self.doc = {"uuid": UID, "longId": "LIJAF97HJJKH", "internalId": internal_id, "issuerTin": issuer_tin,
                    "issuerName": "Berjaya Parts Sdn Bhd", "receiverId": receiver, "status": status,
                    "dateTimeValidated": validated.strftime("%Y-%m-%dT%H:%M:%SZ"), "totalPayableAmount": total}
        self.reject_answer: tuple[int, dict] = (200, {"uuid": UID, "status": "Requested for Rejection"})

    def __call__(self, method, url, headers, body):
        payload = None
        if body and headers.get("Content-Type") == "application/json":
            payload = json.loads(body)
        self.calls.append((method, url, headers, payload))
        if url.endswith("/connect/token"):
            assert b"grant_type=client_credentials" in body and b"scope=InvoicingAPI" in body
            return 200, {"access_token": "tok-123", "expires_in": 3600, "token_type": "Bearer"}
        assert headers["Authorization"] == "Bearer tok-123" and headers["onbehalfof"] == "C1111111111"
        if method == "GET" and url.endswith(f"/api/v1.0/documents/{UID}/raw"):
            return 200, self.doc
        if method == "PUT" and url.endswith(f"/api/v1.0/documents/state/{UID}/state"):
            return self.reject_answer
        return 404, {"error": {"code": "NotFound", "message": "no such document"}}


@pytest.fixture
def setup(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    inv_id = _partial_delivery(client, S, headers)
    with S() as db:
        db.query(Organization).filter(Organization.id == UUID(org_id)).update({"tax_id": "C1111111111"})
        inv = db.query(Invoice).filter(Invoice.id == UUID(inv_id)).one()
        inv.myinvois_uid = UID
        db.query(Supplier).filter(Supplier.id == inv.supplier_id).update({"tax_id": "C2584563200"})
        db.commit()
    MyInvoisClient._tokens.clear()
    fake = FakeMyInvois(validated=datetime.now(timezone.utc) - timedelta(hours=10))
    monkeypatch.setattr(documents_api, "einvoice_client_factory",
                        lambda tin: MyInvoisClient(tin, transport=fake, client_id="cid", client_secret="sec", env="sandbox"))
    return client, S, headers, inv_id, fake


def test_check_stores_status_and_window_and_compares(setup):
    client, S, headers, inv_id, fake = setup
    r = client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["state"] == "valid" and d["open"] is True and 61 <= d["hours_left"] <= 62
    assert d["problems"] == 0, d["checks"]
    assert {c["key"] for c in d["checks"]} == {"status", "total", "number", "supplier_tin", "buyer_tin"}
    assert fake.calls[0][1] == "https://preprod-api.myinvois.hasil.gov.my/connect/token"
    # the decision screen carries it
    dec = client.get(f"/api/v1/invoices/{inv_id}/decision", headers=headers).json()
    assert dec["einvoice"]["uid"] == UID and dec["einvoice"]["open"] is True


def test_mismatches_are_named(setup):
    client, S, headers, inv_id, fake = setup
    fake.doc.update(totalPayableAmount="10600.00", issuerTin="C9999999999")
    d = client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers).json()
    bad = {c["key"] for c in d["checks"] if c["ok"] is False}
    assert bad == {"total", "supplier_tin"} and d["problems"] == 2


def test_reject_within_window_once(setup):
    client, S, headers, inv_id, fake = setup
    client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers)
    assert client.post(f"/api/v1/invoices/{inv_id}/einvoice/reject", json={"reason": ""}, headers=headers).status_code == 400
    r = client.post(f"/api/v1/invoices/{inv_id}/einvoice/reject", json={"reason": "Billed 1,000 units; 600 accepted"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "rejection_requested"
    put = next(c for c in fake.calls if c[0] == "PUT")
    assert put[3] == {"status": "rejected", "reason": "Billed 1,000 units; 600 accepted"}
    again = client.post(f"/api/v1/invoices/{inv_id}/einvoice/reject", json={"reason": "again please"}, headers=headers)
    assert again.status_code == 400 and again.json()["detail"]["code"] == "AlreadyRejected"


def test_reject_after_72_hours_is_refused_without_calling_myinvois(setup):
    client, S, headers, inv_id, fake = setup
    fake.doc["dateTimeValidated"] = (datetime.now(timezone.utc) - timedelta(hours=73)).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers).json()
    assert d["open"] is False and d["hours_left"] == 0
    r = client.post(f"/api/v1/invoices/{inv_id}/einvoice/reject", json={"reason": "Wrong quantity billed"}, headers=headers)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "OperationPeriodOver"
    assert not any(c[0] == "PUT" for c in fake.calls)


def test_myinvois_errors_are_passed_on(setup):
    client, S, headers, inv_id, fake = setup
    client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers)
    fake.reject_answer = (400, {"error": {"code": "ActiveReferencingDocuments", "message": "A credit note references it"}})
    r = client.post(f"/api/v1/invoices/{inv_id}/einvoice/reject", json={"reason": "Wrong quantity billed"}, headers=headers)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "ActiveReferencingDocuments"
    assert client.get(f"/api/v1/invoices/{inv_id}/einvoice", headers=headers).json()["rejected_at"] is None


def test_without_company_tin_says_what_is_missing(setup):
    client, S, headers, inv_id, fake = setup
    with S() as db:
        db.query(Organization).update({"tax_id": None})
        db.commit()
    r = client.post(f"/api/v1/invoices/{inv_id}/einvoice/check", headers=headers)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "NoCompanyTin"


def test_token_is_reused():
    calls = []

    def t(method, url, headers, body):
        calls.append(url)
        if url.endswith("/connect/token"):
            return 200, {"access_token": "t", "expires_in": 3600}
        return 200, {"status": "Valid"}

    MyInvoisClient._tokens.clear()
    c = MyInvoisClient("C1", transport=t, client_id="a", client_secret="b", env="production")
    c.get_document("X")
    c.get_document("Y")
    assert sum(u.endswith("/connect/token") for u in calls) == 1
    assert calls[1].startswith("https://api.myinvois.hasil.gov.my/")


def test_bad_credentials_raise_a_clear_error():
    MyInvoisClient._tokens.clear()
    c = MyInvoisClient("C1", transport=lambda *a: (400, {"error": "invalid_client"}), client_id="a", client_secret="b")
    with pytest.raises(MyInvoisError) as e:
        c.get_document("X")
    assert e.value.code == "invalid_client"
