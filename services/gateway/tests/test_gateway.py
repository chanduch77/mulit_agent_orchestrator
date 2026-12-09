"""Gateway: health, auth (disabled locally / Cognito JWT), rate limiting, SSE, OpenAPI contract."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import fakeredis
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import ValidationError

from gateway.auth import LOCAL_USER, JwtVerifier
from gateway.main import create_app
from gateway.settings import GatewaySettings

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TESTPOOL"
CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi" / "gateway.v1.json"


def _settings(**kw: Any) -> GatewaySettings:
    base: dict[str, Any] = {"environment": "test", "otel_enabled": False, "auth_disabled": True}
    base.update(kw)
    return GatewaySettings(**base)


def _client(settings: GatewaySettings | None = None, redis: Any = None) -> TestClient:
    redis = redis if redis is not None else fakeredis.FakeAsyncRedis(decode_responses=True)
    return TestClient(create_app(settings or _settings(), redis=redis))


def test_health_and_ready() -> None:
    c = _client()
    assert c.get("/healthz").status_code == 200
    r = c.get("/readyz")
    assert r.status_code == 200 and r.json()["checks"] == {"redis": "ok"}


def test_local_auth_bypass_returns_fixed_user_and_correlation_id() -> None:
    r = _client().get("/v1/me", headers={"X-Correlation-ID": "test-corr-0001"})
    assert r.json() == {"user_id": LOCAL_USER, "correlation_id": "test-corr-0001"}
    assert r.headers["X-Correlation-ID"] == "test-corr-0001"


def test_auth_bypass_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="only allowed"):
        GatewaySettings(environment="prod", auth_disabled=True, cognito_issuer=ISSUER)
    with pytest.raises(ValidationError, match="COGNITO_ISSUER"):
        GatewaySettings(environment="prod", auth_disabled=False)


# ---------------------------------------------------------------- JWT
class StaticKeys:
    def __init__(self, public_key: Any) -> None:
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token: str) -> Any:
        return type("K", (), {"key": self.public_key})()


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(key: rsa.RSAPrivateKey, **claims: Any) -> str:
    now = int(time.time())
    body = {"sub": "user-123", "iss": ISSUER, "exp": now + 300, "iat": now,
            "token_use": "access", "client_id": "app-client"}
    body.update(claims)
    return jwt.encode(body, key, algorithm="RS256")


def _jwt_client(key: rsa.RSAPrivateKey) -> TestClient:
    settings = _settings(auth_disabled=False, cognito_issuer=ISSUER, cognito_audience="app-client")
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    app.state.verifier = JwtVerifier(settings, keys=StaticKeys(key.public_key()))
    return TestClient(app)


def test_valid_jwt_accepted(rsa_key: rsa.RSAPrivateKey) -> None:
    r = _jwt_client(rsa_key).get("/v1/me", headers={"Authorization": f"Bearer {_token(rsa_key)}"})
    assert r.status_code == 200 and r.json()["user_id"] == "user-123"


@pytest.mark.parametrize("claims", [
    {"exp": int(time.time()) - 10},                 # expired
    {"iss": "https://evil.example.com"},            # wrong issuer
    {"client_id": "other-client"},                  # wrong app client
    {"token_use": "refresh"},                       # wrong token type
])
def test_bad_jwts_rejected(rsa_key: rsa.RSAPrivateKey, claims: dict[str, Any]) -> None:
    r = _jwt_client(rsa_key).get("/v1/me", headers={"Authorization": f"Bearer {_token(rsa_key, **claims)}"})
    assert r.status_code == 401


def test_missing_or_foreign_signed_token_rejected(rsa_key: rsa.RSAPrivateKey) -> None:
    c = _jwt_client(rsa_key)
    assert c.get("/v1/me").status_code == 401
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert c.get("/v1/me", headers={"Authorization": f"Bearer {_token(other)}"}).status_code == 401


# ---------------------------------------------------------------- rate limit + SSE
def test_rate_limit_returns_429_after_limit() -> None:
    c = _client(_settings(rate_limit_per_minute=3))
    codes = [c.get("/v1/me").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_sse_demo_stream() -> None:
    r = _client().get("/v1/stream/demo?steps=3&interval_ms=10")
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [b for b in r.text.split("\n\n") if b.startswith("id:") or b.startswith("event:")]
    steps = [json.loads(b.split("data: ", 1)[1]) for b in events if "event: step" in b]
    assert [s["step"] for s in steps] == [1, 2, 3]
    assert "event: done" in r.text


# ---------------------------------------------------------------- contract
def test_openapi_matches_committed_contract() -> None:
    """Breaking the API without updating contracts/ (and bumping the version) fails CI.
    Regenerate with: make contracts"""
    live = create_app(_settings(), redis=fakeredis.FakeAsyncRedis()).openapi()
    assert CONTRACT.exists(), "run `make contracts`"
    assert live == json.loads(CONTRACT.read_text())
