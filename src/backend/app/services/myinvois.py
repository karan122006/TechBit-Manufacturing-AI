"""MyInvois (LHDN e-invoicing) API client.

TechBit connects as an intermediary system: one client id and secret for TechBit, and every call is
made on behalf of one customer company (its TIN in the ``onbehalfof`` header). Endpoints follow the
MyInvois SDK (sdk.myinvois.hasil.gov.my):

  POST {identity}/connect/token                        client credentials, scope InvoicingAPI
  GET  /api/v1.0/documents/{uuid}/raw                  the document and its MyInvois metadata
  PUT  /api/v1.0/documents/state/{uuid}/state          {"status": "rejected", "reason": ...}

A buyer may request rejection only within 72 hours of the document being validated, and only once.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.config import settings

BASE_URLS = {
    "sandbox": "https://preprod-api.myinvois.hasil.gov.my",
    "production": "https://api.myinvois.hasil.gov.my",
}

# transport(method, url, headers, body_bytes) -> (status_code, parsed_json_or_text)
Transport = Callable[[str, str, dict[str, str], Optional[bytes]], tuple[int, Any]]


class MyInvoisError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, Any]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") or "{}"
        status = e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise MyInvoisError(0, "Unreachable", f"MyInvois could not be reached ({e.__class__.__name__})") from e
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, raw


def _error_from(status: int, body: Any) -> MyInvoisError:
    """Read MyInvois' standard error response ({"error": {"code", "message", "details"}} or flat)."""
    code, message = f"HTTP{status}", "MyInvois refused the request"
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        code = str(err.get("code") or err.get("error") or code)
        message = str(err.get("message") or err.get("error_description") or err.get("details") or message)
        details = err.get("details")
        if isinstance(details, list) and details:
            first = details[0]
            if isinstance(first, dict):
                code = str(first.get("code") or code)
                message = str(first.get("message") or message)
    return MyInvoisError(status, code, message)


@dataclass
class _Token:
    value: str
    expires: float


class MyInvoisClient:
    _tokens: dict[tuple[str, str], _Token] = {}
    _lock = threading.Lock()

    def __init__(self, on_behalf_of: str, transport: Optional[Transport] = None,
                 client_id: Optional[str] = None, client_secret: Optional[str] = None, env: Optional[str] = None):
        self.tin = (on_behalf_of or "").strip()
        self.client_id = client_id if client_id is not None else settings.myinvois_client_id
        self.client_secret = client_secret if client_secret is not None else settings.myinvois_client_secret
        self.base = BASE_URLS.get((env or settings.myinvois_env).lower(), BASE_URLS["sandbox"])
        self.transport = transport or _urllib_transport

    @staticmethod
    def configured() -> bool:
        return bool(settings.myinvois_client_id.strip() and settings.myinvois_client_secret.strip())

    def _token(self) -> str:
        key = (self.base + self.client_id, self.tin)
        with self._lock:
            tok = self._tokens.get(key)
            if tok and tok.expires > time.monotonic() + 60:
                return tok.value
        body = urllib.parse.urlencode({
            "client_id": self.client_id, "client_secret": self.client_secret,
            "grant_type": "client_credentials", "scope": "InvoicingAPI",
        }).encode()
        status, data = self.transport("POST", f"{self.base}/connect/token",
                                      {"Content-Type": "application/x-www-form-urlencoded", "onbehalfof": self.tin}, body)
        if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            raise _error_from(status, data) if status else MyInvoisError(0, "Unreachable", "MyInvois could not be reached")
        tok = _Token(data["access_token"], time.monotonic() + float(data.get("expires_in") or 3600))
        with self._lock:
            self._tokens[key] = tok
        return tok.value

    def _call(self, method: str, path: str, payload: Optional[dict] = None) -> Any:
        headers = {"Authorization": f"Bearer {self._token()}", "Accept": "application/json", "onbehalfof": self.tin}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        status, data = self.transport(method, f"{self.base}{path}", headers, body)
        if status == 401:  # token revoked or expired early: log in once more
            with self._lock:
                self._tokens.pop((self.base + self.client_id, self.tin), None)
            headers["Authorization"] = f"Bearer {self._token()}"
            status, data = self.transport(method, f"{self.base}{path}", headers, body)
        if status < 200 or status >= 300:
            raise _error_from(status, data)
        return data

    def get_document(self, uuid: str) -> dict[str, Any]:
        return self._call("GET", f"/api/v1.0/documents/{urllib.parse.quote(uuid)}/raw")

    def reject_document(self, uuid: str, reason: str) -> dict[str, Any]:
        return self._call("PUT", f"/api/v1.0/documents/state/{urllib.parse.quote(uuid)}/state",
                          {"status": "rejected", "reason": reason})
