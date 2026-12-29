"""Security headers, the per-address auth rate limit, and upload byte-type checking."""
import pytest

from app.services.account_tokens import auth_rate_limiter
from app.services.documents import validate_file
from tests.test_step3_workflow import env  # noqa: F401  (env is a fixture)


def test_security_headers_present(env):  # noqa: F811
    client, _, _ = env
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_auth_rate_limit_blocks_a_flood_from_one_address():
    auth_rate_limiter.clear()

    class Req:  # minimal stand-in for a Starlette request
        def __init__(self, host): self.client = type("C", (), {"host": host})()

    real = Req("203.0.113.9")
    allowed = sum(not auth_rate_limiter.blocked(real) for _ in range(70))
    assert allowed == 60  # the 61st+ within the minute are blocked
    assert auth_rate_limiter.blocked(Req("203.0.113.10")) is False  # a different address is unaffected
    assert auth_rate_limiter.blocked(Req("testclient")) is False  # the test client is never limited


@pytest.mark.parametrize("ct,head,ok", [
    ("image/png", b"\x89PNG\r\n\x1a\n...", True),
    ("application/pdf", b"%PDF-1.7 ...", True),
    ("image/png", b"<svg onload=alert(1)>", False),      # script renamed .png
    ("application/pdf", b"<html><script>evil</script>", False),
])
def test_upload_rejects_bytes_that_do_not_match_the_type(ct, head, ok):
    ext = {"image/png": "a.png", "application/pdf": "a.pdf"}[ct]
    if ok:
        validate_file(ext, ct, head)
    else:
        with pytest.raises(ValueError):
            validate_file(ext, ct, head)
