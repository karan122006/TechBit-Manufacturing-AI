"""Escalating a problem: who can receive it, what is recorded, and the email that goes out."""
from app.services import exceptions as exc_service
from tests.test_payment_decision import _partial_delivery
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _setup(client, S):
    headers, org_id, _ = _admin_setup(client, S)
    _partial_delivery(client, S, headers)
    exc = client.get("/api/v1/exceptions", headers=headers).json()[0]
    return headers, exc


def _member(client, headers, email, role):
    r = client.post("/api/v1/users/", json={"email": email, "full_name": "Siti", "role": role, "password": "pass123"}, headers=headers)
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "pass123"}).json()["access_token"]
    return r.json()["id"], {"Authorization": f"Bearer {token}"}


TEXT = {"issue": "Billed 1000, received 600", "fix": "Ask for a credit note"}


def test_escalate_to_a_teammate_records_priority_and_emails_them(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, exc = _setup(client, S)
    uid, siti = _member(client, headers, "siti@acme.my", "manager")
    url = f"/api/v1/exceptions/{exc['id']}/escalate"
    sent = []
    # escalate_exception imports it at call time, so patch the source
    monkeypatch.setattr("app.services.mailer.send_email", lambda to, subject, body, **kw: sent.append((to, subject, body)) and None)

    assert client.post(url, json={"kind": "team", "user_id": uid, **TEXT}, headers=headers).status_code == 400  # no priority
    assert client.post(url, json={"kind": "team", "user_id": uid, "priority": "urgent", **TEXT}, headers=headers).status_code == 422
    r = client.post(url, json={"kind": "team", "user_id": uid, "priority": "high", "subject": "Fix\r\nBcc: x@y.z", **TEXT}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["emailed"] is True and len(sent) == 1
    to, subject, body = sent[0]
    assert to == "siti@acme.my" and "\n" not in subject and "\r" not in subject
    assert TEXT["issue"] in body and TEXT["fix"] in body and "Priority: High" in body

    seen = next(e for e in client.get("/api/v1/exceptions", headers=siti).json() if e["id"] == exc["id"])
    assert (seen["status"], seen["priority"], seen["escalated_to_id"], seen["serious"]) == ("escalated", "high", uid, True)
    assert client.get("/api/v1/dashboard/notifications", headers=siti).json()["mine"]["count"] == 1
    assert "mine" not in client.get("/api/v1/dashboard/notifications", headers=headers).json()
    assert TEXT["fix"] in client.get(f"/api/v1/exceptions/{exc['id']}/history", headers=headers).json()[-1]["comment"]
    assert client.get("/api/v1/dashboard/overview", headers=headers).json()["serious"]["count"] >= 1
    # Being handed the problem must not stop that person from being allowed to decide it
    with S() as db:
        row = db.query(exc_service.ExceptionRecord).filter_by(priority="high").one()
        assert row.assigned_to is None


def test_escalate_outside_needs_a_real_address_and_more_than_a_clerk(env):  # noqa: F811
    client, S, _ = env
    headers, exc = _setup(client, S)
    _, clerk = _member(client, headers, "clerk@acme.my", "clerk")
    url = f"/api/v1/exceptions/{exc['id']}/escalate"
    out = {"kind": "supplier", "name": "Berjaya Parts", "email": "sales@berjaya.my", **TEXT}
    assert client.post(url, json=out, headers=clerk).status_code == 400
    assert client.post(url, json={**out, "email": "not-an-email"}, headers=headers).status_code == 422
    assert client.post(url, json={**out, "email": None}, headers=headers).status_code == 400
    r = client.post(url, json=out, headers=headers)
    # No SMTP in tests: nothing is claimed as sent, and the message comes back for the person to send
    assert r.status_code == 200 and r.json()["emailed"] is False and "Eunomic:" not in r.json()["body"]


def test_cannot_escalate_to_another_company_or_without_a_person(env):  # noqa: F811
    client, S, _ = env
    headers, exc = _setup(client, S)
    other, _, _ = _admin_setup(client, S)
    stranger = client.get("/api/v1/users/", headers=other).json()[0]["id"]
    r = client.post(f"/api/v1/exceptions/{exc['id']}/escalate", json={"kind": "team", "user_id": stranger, "priority": "low", **TEXT}, headers=headers)
    assert r.status_code == 400
    assert client.post(f"/api/v1/exceptions/{exc['id']}/actions?action=escalate", headers=headers).status_code == 400


def test_only_an_admin_sets_positions(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    r = client.post("/api/v1/users/invite", json={"email": "ali@acme.my", "full_name": "Ali", "position": "Storekeeper"}, headers=headers)
    assert r.status_code == 201
    assert any(u["position"] == "Storekeeper" for u in client.get("/api/v1/users/", headers=headers).json())
    uid, siti = _member(client, headers, "siti@acme.my", "manager")
    assert client.put(f"/api/v1/users/{uid}", json={"position": "CEO"}, headers=siti).status_code == 403
    assert client.put(f"/api/v1/users/{uid}", json={"position": "Buyer"}, headers=headers).json()["position"] == "Buyer"


def test_an_invited_teammate_can_be_chosen_but_a_turned_off_one_cannot(env):  # noqa: F811
    client, S, _ = env
    headers, exc = _setup(client, S)
    uid = client.post("/api/v1/users/invite", json={"email": "ali@acme.my", "full_name": "Ali"}, headers=headers).json()["user_id"]
    member = lambda: next(u for u in client.get("/api/v1/users/", headers=headers).json() if u["id"] == uid)  # noqa: E731
    assert member()["invited"] is True and member()["is_active"] is False
    body = {"kind": "team", "user_id": uid, "priority": "low", **TEXT}
    r = client.post(f"/api/v1/exceptions/{exc['id']}/escalate", json=body, headers=headers)
    assert r.status_code == 200 and r.json()["to"] == "ali@acme.my" and r.json()["email_problem"]

    off, _ = _member(client, headers, "siti@acme.my", "manager")
    client.put(f"/api/v1/users/{off}", json={"is_active": False}, headers=headers)
    assert client.post(f"/api/v1/exceptions/{exc['id']}/escalate", json={**body, "user_id": off}, headers=headers).status_code == 400


ACCOUNT = {"host": "smtp.acme.my", "port": 587, "username": "ap@acme.my", "password": "s3cret-app-pw", "from_email": "ap@acme.my"}


def test_email_account_is_saved_only_when_it_works_and_never_shown(env, monkeypatch):  # noqa: F811
    from app.models.org import Organization
    from app.services import mailer

    client, S, _ = env
    headers, exc = _setup(client, S)
    _, clerk = _member(client, headers, "clerk@acme.my", "clerk")
    url, used = "/api/v1/orgs/email-account", []
    outcome = ["The email provider refused the username or password"]
    monkeypatch.setattr(mailer, "send_email", lambda to, subject, body, reply_to=None, account=None: used.append(account) or outcome[0])

    assert client.get(url, headers=headers).json() == {"connected": False, "own_account": False}
    assert client.put(url, json=ACCOUNT, headers=clerk).status_code == 403
    assert client.put(url, json={**ACCOUNT, "host": "bad host/x"}, headers=headers).status_code == 422
    r = client.put(url, json=ACCOUNT, headers=headers)
    assert r.status_code == 400 and "refused" in r.json()["detail"]
    assert client.get(url, headers=headers).json()["connected"] is False

    outcome[0] = None
    r = client.put(url, json=ACCOUNT, headers=headers)
    assert r.status_code == 200 and r.json()["connected"] is True and ACCOUNT["password"] not in r.text
    assert ACCOUNT["password"] not in client.get("/api/v1/orgs/", headers=headers).text
    assert "host" not in client.get(url, headers=clerk).json()
    with S() as db:
        assert ACCOUNT["password"] not in db.query(Organization).filter(Organization.smtp_host.is_not(None)).one().smtp_password_enc

    # The saved password must not be sent to a different server
    assert client.put(url, json={**ACCOUNT, "password": None, "host": "smtp.evil.example"}, headers=headers).status_code == 400
    assert client.put(url, json={**ACCOUNT, "password": None}, headers=headers).status_code == 200

    r = client.post(f"/api/v1/exceptions/{exc['id']}/escalate", json={"kind": "other", "name": "Lim", "email": "lim@audit.my", **TEXT}, headers=headers)
    assert r.json()["emailed"] is True and used[-1].password == ACCOUNT["password"] and "ap@acme.my" in used[-1].sender
    assert client.delete(url, headers=headers).json()["connected"] is False


def test_records_reject_bad_values(env):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    other, _, _ = _admin_setup(client, S)
    post = lambda path, body, h=headers: client.post(f"/api/v1/{path}/", json=body, headers=h)  # noqa: E731
    assert post("suppliers", {"display_name": "  "}).status_code == 422
    assert post("suppliers", {"display_name": "A", "contact_email": "nope"}).status_code == 422
    sup = post("suppliers", {"display_name": " Acme ", "contact_email": ""}).json()
    assert sup["display_name"] == "Acme" and sup["contact_email"] is None
    line = {"line_no": 1, "description": "x", "qty_ordered": 5, "uom": "kg", "unit_price": 2, "amount": 10}
    po = {"supplier_id": sup["id"], "po_number": "PO-1", "ordered_at": "2026-12-01", "total_amount": 10, "lines": [line]}
    assert post("purchase-orders", {**po, "lines": [{**line, "qty_ordered": 0}]}).status_code == 422
    assert post("purchase-orders", po, other).status_code == 404  # another company's supplier
    assert post("purchase-orders", po).status_code == 201
    assert post("purchase-orders", po).status_code == 409


def test_admin_creates_positions(env):  # noqa: F811
    client, S, _ = env
    headers, org_id, _ = _admin_setup(client, S)
    url = f"/api/v1/orgs/{org_id}"
    assert client.put(url, json={"positions": ["Buyer", " Storekeeper "]}, headers=headers).json()["positions"] == ["Buyer", "Storekeeper"]
    assert client.put(url, json={"positions": [" "]}, headers=headers).status_code == 422
