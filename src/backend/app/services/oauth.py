"""Sign in with an outside account (Google, Microsoft): OpenID Connect code flow with state, nonce and PKCE."""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from jose import JWTError, jwt

from app.config import settings

log = logging.getLogger("techbit.oauth")

MICROSOFT_PERSONAL = "9188040d-6c67-4c5b-b112-36a304b66dad"  # the tenant of every outlook.com / hotmail / live account
PROVIDERS = {
    "google": {
        "label": "Google",
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
    },
    "microsoft": {
        "label": "Microsoft",
        "authorize": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
    },
}


class SignInError(Exception):
    """Why the sign-in stopped, in words for the person."""


def client(provider: str) -> tuple[str, str]:
    return getattr(settings, f"{provider}_client_id").strip(), getattr(settings, f"{provider}_client_secret").strip()


def ready(provider: str) -> bool:
    return provider in PROVIDERS and all(client(provider))


def url(provider: str, step: str) -> str:
    # Always the public address: the cookie set on the way out must come back on the same host
    return f"{settings.public_app_url.rstrip('/')}/api/v1/auth/oauth/{provider}/{step}"


def begin(provider: str) -> tuple[str, dict[str, str]]:
    """The provider's sign-in address, and what must be remembered until the person comes back."""
    keep = {"provider": provider, "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48)}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(keep["verifier"].encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "client_id": client(provider)[0], "redirect_uri": url(provider, "callback"), "response_type": "code",
        "scope": "openid email profile", "state": keep["state"], "nonce": keep["nonce"],
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    })
    return f"{PROVIDERS[provider]['authorize']}?{query}", keep


def exchange(provider: str, code: str, verifier: str) -> dict[str, Any]:
    """Swap the one-time code for the provider's signed statement of who this is."""
    import httpx2 as httpx

    client_id, secret = client(provider)
    label = PROVIDERS[provider]["label"]
    try:
        r = httpx.post(PROVIDERS[provider]["token"], timeout=15, data={
            "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
            "client_id": client_id, "client_secret": secret, "redirect_uri": url(provider, "callback"),
        })
        body = r.json()
        if r.status_code != 200:
            log.warning("%s refused the sign-in: %s", provider, body.get("error"))
            if body.get("error") == "invalid_client":
                raise SignInError(f"{label} did not accept this app's client ID or secret. Check them in the server settings.")
            raise SignInError(f"{label} did not complete the sign-in. Try again.")
        # Read without checking the signature: it came straight from the provider over verified TLS (OIDC Core 3.1.3.7)
        return jwt.get_unverified_claims(body["id_token"])
    except (httpx.HTTPError, ValueError, KeyError, JWTError) as exc:
        log.warning("%s sign-in failed: %s", provider, exc.__class__.__name__)
        raise SignInError(f"Could not reach {label}. Check the internet connection and try again.")


def identity(provider: str, claims: dict[str, Any], nonce: str) -> tuple[str, str]:
    """The person's verified email and name, or SignInError."""
    label = PROVIDERS[provider]["label"]
    tenant = claims.get("tid")
    issuers = ("https://accounts.google.com", "accounts.google.com") if provider == "google" else (f"https://login.microsoftonline.com/{tenant}/v2.0",)
    if (claims.get("iss") not in issuers or claims.get("aud") != client(provider)[0]
            or claims.get("nonce") != nonce or float(claims.get("exp") or 0) < time.time() - 60):
        raise SignInError(f"{label}'s answer could not be trusted. Try again.")
    # A Microsoft work account can carry any email its admin typed in; xms_edov says the domain was proven
    proven = claims.get("email_verified") if provider == "google" else (tenant == MICROSOFT_PERSONAL or claims.get("xms_edov"))
    email = str(claims.get("email") or "").strip().lower()
    if not email or str(proven).lower() not in ("true", "1"):
        raise SignInError(f"{label} has not verified the email on that account. Sign in with your email and password instead.")
    return email, str(claims.get("name") or email).strip()[:255]
