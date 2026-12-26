"""Subscriptions recorded by hand: trial for new companies, payments extend by months, lapsed = read-only."""
from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

from app.models.org import Organization
from app.models.user import User
from app.services.subscription import record_payment, status
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _staff(client, S):
    headers, _, email = _admin_setup(client, S)
    with S() as db:
        db.query(User).filter(User.email == email).update({"is_superuser": True})
        db.commit()
    return headers


def test_new_company_starts_a_trial(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    s = client.get("/api/v1/orgs/subscription", headers=headers).json()
    assert s["state"] == "trial" and s["days_left"] == 14 and s["read_only"] is False and s["price_usd_month"] == 300


def test_lapsed_company_reads_and_exports_but_cannot_write(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    with S() as db:
        db.query(Organization).filter(Organization.id == UUID(org_id)).update({"paid_until": date.today() - timedelta(days=8)})
        db.commit()
    assert client.get("/api/v1/orgs/subscription", headers=headers).json()["state"] == "lapsed"
    r = client.post("/api/v1/suppliers/", json={"display_name": "New Supplier"}, headers=headers)
    assert r.status_code == 402 and "renew" in r.text
    assert client.get("/api/v1/suppliers/", headers=headers).status_code == 200
    assert client.get("/api/v1/integrations/export/suppliers", headers=headers).status_code == 200
    # signing out still works
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200


def test_grace_days_still_allow_writes(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    with S() as db:
        db.query(Organization).filter(Organization.id == UUID(org_id)).update({"paid_until": date.today() - timedelta(days=3)})
        db.commit()
    assert client.get("/api/v1/orgs/subscription", headers=headers).json()["state"] == "grace"
    assert client.post("/api/v1/suppliers/", json={"display_name": "Still fine"}, headers=headers).status_code == 201


def test_staff_record_a_payment_and_the_company_writes_again(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    with S() as db:
        db.query(Organization).filter(Organization.id == UUID(org_id)).update({"paid_until": date.today() - timedelta(days=30)})
        db.commit()
    staff = _staff(client, S)
    assert client.post(f"/api/v1/platform/companies/{org_id}/payments", json={"months": 3}, headers=staff).status_code == 400
    r = client.post(f"/api/v1/platform/companies/{org_id}/payments", json={"months": 3, "reference": "FPX 88120", "amount": "900"}, headers=staff)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "active"
    assert client.post("/api/v1/suppliers/", json={"display_name": "Back"}, headers=headers).status_code == 201
    listing = client.get("/api/v1/platform/companies", headers=staff).json()
    assert any(c["id"] == org_id and c["state"] == "active" for c in listing)


def test_company_admins_are_not_staff(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    assert client.get("/api/v1/platform/companies", headers=headers).status_code == 403
    assert client.post(f"/api/v1/platform/companies/{org_id}/payments", json={"months": 12, "reference": "x"}, headers=headers).status_code == 403


def test_payment_months_arithmetic():
    class O:  # minimal stand-in
        plan, subscription_status, paid_until = "standard", "trial", date(2027, 1, 31)

    class DB:
        def add(self, o): pass
        def commit(self): pass

    o = O()
    s = record_payment(DB(), o, 1, today=date(2027, 1, 10))
    assert o.paid_until == date(2027, 2, 28)  # from the later of today and paid-until; end of month kept in range
    s = record_payment(DB(), o, 12, today=date(2027, 6, 1))
    assert o.paid_until == date(2028, 6, 1) and s["state"] == "active"
    assert status(o, today=date(2028, 6, 9))["state"] == "lapsed"
