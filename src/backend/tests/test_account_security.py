"""Password reset, invitations, password change, sign-in throttling by address, request size."""
from __future__ import annotations

from app.config import settings
from app.services.account_tokens import password_problem
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)


def _login(client, email, password):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _token_from(url: str) -> str:
    return url.split("token=", 1)[1]


def test_password_rules():
    assert password_problem("short1") is not None
    assert password_problem("1234567890123") is not None
    assert password_problem("karanpatel-2027", "karanpatel@x.my") is not None
    assert password_problem("Brass-fittings-27") is None


def test_invite_then_accept_then_sign_in(env):  # noqa: F811
    client, S, _ = env
    admin, org_id, _ = _admin_setup(client, S)
    r = client.post("/api/v1/users/invite", json={"email": "Siti@Acme.my", "full_name": "Siti", "role": "clerk"}, headers=admin)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["emailed"] is False and "/accept-invite?token=" in body["invite_url"]
    token = _token_from(body["invite_url"])

    # not usable before accepting
    assert _login(client, "siti@acme.my", "anything-at-all").status_code == 401
    pv = client.post("/api/v1/auth/invite/preview", json={"token": token}).json()
    assert pv["email"] == "siti@acme.my" and pv["company"] == "Manufacturer Sdn Bhd"

    assert client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "short"}).status_code == 400
    assert client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "Brass-fittings-27"}).status_code == 200
    # the link works once
    assert client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "Brass-fittings-28"}).status_code == 400
    r = _login(client, "siti@acme.my", "Brass-fittings-27")
    assert r.status_code == 200
    me = client.get("/api/v1/users/", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.status_code == 200 and any(u["email"] == "siti@acme.my" for u in me.json())


def test_clerk_cannot_invite_and_controller_cannot_invite_admins(env):  # noqa: F811
    client, S, _ = env
    admin, _, _ = _admin_setup(client, S)
    for email, role in (("clerk@acme.my", "clerk"), ("ctl@acme.my", "controller")):
        url = client.post("/api/v1/users/invite", json={"email": email, "role": role}, headers=admin).json()["invite_url"]
        client.post("/api/v1/auth/invite/accept", json={"token": _token_from(url), "password": "Brass-fittings-27"})
    clerk = {"Authorization": "Bearer " + _login(client, "clerk@acme.my", "Brass-fittings-27").json()["access_token"]}
    ctl = {"Authorization": "Bearer " + _login(client, "ctl@acme.my", "Brass-fittings-27").json()["access_token"]}
    assert client.post("/api/v1/users/invite", json={"email": "a@acme.my", "role": "viewer"}, headers=clerk).status_code == 403
    assert client.post("/api/v1/users/invite", json={"email": "b@acme.my", "role": "admin"}, headers=ctl).status_code == 403
    assert client.post("/api/v1/users/invite", json={"email": "c@acme.my", "role": "clerk"}, headers=ctl).status_code == 201


def test_password_reset_flow_and_old_sessions_end(env):  # noqa: F811
    client, S, _ = env
    admin, _, email = _admin_setup(client, S)
    # unknown email gets the same answer (no account discovery)
    a = client.post("/api/v1/auth/password-reset/request", json={"email": "nobody@x.my"})
    b = client.post("/api/v1/auth/password-reset/request", json={"email": email})
    assert a.status_code == b.status_code == 200 and a.json() == b.json()

    me_id = client.get("/api/v1/auth/me", headers=admin).json()["id"]
    url = client.post(f"/api/v1/users/{me_id}/reset-link", headers=admin).json()["url"]
    token = _token_from(url)
    assert client.post("/api/v1/auth/password-reset/confirm", json={"token": "nope", "new_password": "Brass-fittings-27"}).status_code == 400
    r = client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "Brass-fittings-27"})
    assert r.status_code == 200, r.text
    # the token issued before the change no longer works; the new password does
    assert client.get("/api/v1/auth/me", headers=admin).status_code == 401
    assert _login(client, email, "pass123").status_code == 401
    assert _login(client, email, "Brass-fittings-27").status_code == 200
    assert client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "Brass-fittings-29"}).status_code == 400


def test_reset_link_for_another_company_member_is_refused(env):  # noqa: F811
    client, S, _ = env
    a, _, _ = _admin_setup(client, S)
    b, _, _ = _admin_setup(client, S)
    a_id = client.get("/api/v1/auth/me", headers=a).json()["id"]
    assert client.post(f"/api/v1/users/{a_id}/reset-link", headers=b).status_code == 404


def test_change_password_needs_the_current_one(env):  # noqa: F811
    client, S, _ = env
    admin, _, email = _admin_setup(client, S)
    assert client.post("/api/v1/auth/change-password", json={"current_password": "wrong", "new_password": "Brass-fittings-27"}, headers=admin).status_code == 400
    assert client.post("/api/v1/auth/change-password", json={"current_password": "pass123", "new_password": "Brass-fittings-27"}, headers=admin).status_code == 200
    assert _login(client, email, "Brass-fittings-27").status_code == 200


def test_many_failed_sign_ins_from_one_address_are_slowed(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    monkeypatch.setattr(settings, "login_max_failures_per_ip", 6)
    for i in range(6):
        assert _login(client, f"spray{i}@x.my", "guess-guess").status_code == 401
    r = _login(client, "spray99@x.my", "guess-guess")
    assert r.status_code == 429


def test_oversized_upload_is_refused_before_reading(env):  # noqa: F811
    client, S, _ = env
    admin, _, _ = _admin_setup(client, S)
    big = b"%PDF-1.4\n" + b"0" * ((settings.max_upload_mb + 3) * 1024 * 1024)
    r = client.post("/api/v1/documents/upload", files={"file": ("big.pdf", big, "application/pdf")}, headers=admin)
    assert r.status_code == 413


def test_hosted_sign_up_requires_a_proper_password(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    monkeypatch.setattr(settings, "app_env", "production")
    r = client.post("/api/v1/auth/register", json={"email": "new@acme.my", "full_name": "New", "password": "pass123"})
    assert r.status_code == 400
    r = client.post("/api/v1/auth/register", json={"email": "new@acme.my", "full_name": "New", "password": "Brass-fittings-27"})
    assert r.status_code == 201
