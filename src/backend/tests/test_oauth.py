"""Sign in with Google or Microsoft: who gets in, who is asked for a company, and what is refused."""
import time
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import settings
from app.models.user import User
from app.services import oauth
from tests.test_step3_workflow import _admin_setup, env  # noqa: F401  (env is a fixture)

BASE = "/api/v1/auth/oauth"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    for p in ("google", "microsoft"):
        monkeypatch.setattr(settings, f"{p}_client_id", f"{p}-id")
        monkeypatch.setattr(settings, f"{p}_client_secret", "test-secret")
    monkeypatch.setattr(settings, "public_app_url", "http://testserver")


def _sign_in(client, monkeypatch, provider="google", state=None, code="c", **claims):
    """Walk through the provider and back; returns the answer of /finish."""
    r = client.get(f"{BASE}/{provider}/start", follow_redirects=False)
    sent = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    assert sent["redirect_uri"] == f"http://testserver{BASE}/{provider}/callback" and sent["code_challenge_method"] == "S256"
    answer = {"iss": "https://accounts.google.com", "aud": f"{provider}-id", "exp": time.time() + 60, "nonce": sent["nonce"],
              "email_verified": True, "name": "Siti Aminah", **claims}
    monkeypatch.setattr(oauth, "exchange", lambda *a: answer)
    r = client.get(f"{BASE}/{provider}/callback", params={"code": code, "state": state or sent["state"]}, follow_redirects=False)
    assert r.headers["location"] == "http://testserver/?signin=done"
    return client.post(f"{BASE}/finish", json={})


def _me(client, r):
    return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()


def test_new_person_names_a_company_then_signs_straight_in(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    r = _sign_in(client, monkeypatch, email="Siti@Acme.my")
    assert r.json() == {"access_token": None, "email": "siti@acme.my", "full_name": "Siti Aminah"}
    with S() as db:
        assert db.query(User).filter_by(email="siti@acme.my").first() is None  # nothing is created until they confirm
    me = _me(client, client.post(f"{BASE}/finish", json={"company": "Acme", "full_name": "Siti A"}))
    assert (me["email"], me["full_name"], me["role"]) == ("siti@acme.my", "Siti A", "admin")
    assert client.post(f"{BASE}/finish", json={}).status_code == 400  # used up
    assert _me(client, _sign_in(client, monkeypatch, email="siti@acme.my"))["id"] == me["id"]


def test_invited_person_joins_and_switched_off_person_does_not(env, monkeypatch):  # noqa: F811
    client, S, _ = env
    headers, _, _ = _admin_setup(client, S)
    uid = client.post("/api/v1/users/invite", json={"email": "ali@acme.my", "full_name": "Ali", "role": "clerk"}, headers=headers).json()["user_id"]
    me = _me(client, _sign_in(client, monkeypatch, email="ali@acme.my"))
    assert (me["id"], me["role"]) == (uid, "clerk")
    client.put(f"/api/v1/users/{uid}", json={"is_active": False}, headers=headers)
    assert _sign_in(client, monkeypatch, email="ali@acme.my").status_code == 403


@pytest.mark.parametrize("bad", [
    {"email_verified": False}, {"aud": "another-app"}, {"iss": "https://evil.example"}, {"nonce": "x"}, {"exp": 1},
    {"state": "forged"}, {"code": ""}, {"email": ""},
])
def test_untrusted_answers_are_refused(env, monkeypatch, bad):  # noqa: F811
    client, _, _ = env
    assert _sign_in(client, monkeypatch, **{"email": "siti@acme.my", **bad}).status_code == 400


def test_microsoft_work_email_must_be_proven(env, monkeypatch):  # noqa: F811
    client, _, _ = env

    def go(tid, **kw):
        return _sign_in(client, monkeypatch, "microsoft", email="boss@acme.my", tid=tid, iss=f"https://login.microsoftonline.com/{tid}/v2.0", **kw)

    assert go("attacker-tenant").status_code == 400  # an admin there can type anyone's email
    assert go("acme-tenant", xms_edov=False).status_code == 400
    assert go("acme-tenant", xms_edov=True).status_code == 200
    assert go(oauth.MICROSOFT_PERSONAL).status_code == 200


def test_sign_in_cookie_is_not_a_session_and_a_session_is_not_a_sign_in(env):  # noqa: F811
    client, S, _ = env
    client.get(f"{BASE}/google/start", follow_redirects=False)
    cookie = client.cookies.get("eunomic_signin")
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cookie}"}).status_code == 401
    assert client.post(f"{BASE}/finish", json={}).status_code == 400  # started, never came back
