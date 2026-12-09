"""Unit tests: settings, correlation ids, JSON logging, event envelope, health router."""
from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from py_common.correlation import HEADER, CorrelationIdMiddleware, get_correlation_id, set_correlation_id
from py_common.events import EventEnvelope
from py_common.health import health_router
from py_common.logging import JsonFormatter
from py_common.settings import ServiceSettings, url_from_secret


def test_url_from_secret_escapes_and_requires_tls() -> None:
    url = url_from_secret({"username": "svc", "password": "p@ss/w:rd", "host": "db.internal",
                           "port": 5432, "dbname": "analyst"})
    assert url == "postgresql+psycopg://svc:p%40ss%2Fw%3Ard@db.internal:5432/analyst?sslmode=require"


def test_database_url_uses_psycopg3_driver() -> None:
    s = ServiceSettings(database_url=SecretStr("postgresql://u:p@localhost:5433/analyst"))
    assert s.resolved_database_url == "postgresql+psycopg://u:p@localhost:5433/analyst"
    assert ServiceSettings().resolved_database_url is None


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/cid")
    def cid() -> dict[str, str | None]:
        return {"cid": get_correlation_id()}

    return app


def test_correlation_id_is_propagated_or_minted() -> None:
    client = TestClient(_app())
    r = client.get("/cid", headers={HEADER: "abc12345-request"})
    assert r.json()["cid"] == "abc12345-request" and r.headers[HEADER] == "abc12345-request"
    r = client.get("/cid", headers={HEADER: "bad id with spaces"})  # rejected -> new id
    assert r.json()["cid"] != "bad id with spaces" and len(r.json()["cid"]) == 32
    r = client.get("/cid")
    assert r.headers[HEADER] == r.json()["cid"]


def test_json_log_has_correlation_and_redacts_secrets() -> None:
    set_correlation_id("corr-12345678")
    record = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": "hello %s", "args": ("x",)})
    record.api_key = "sk-should-not-appear"
    record.ticker = "AAPL"
    out = json.loads(JsonFormatter("svc").format(record))
    set_correlation_id(None)
    assert out["msg"] == "hello x" and out["service"] == "svc"
    assert out["correlation_id"] == "corr-12345678"
    assert out["api_key"] == "[REDACTED]" and out["ticker"] == "AAPL"


def test_event_envelope_defaults_and_validation() -> None:
    e = EventEnvelope(type="prices.updated", source="market-data", payload={"company_ids": [1]})
    assert isinstance(e.id, uuid.UUID) and e.version == 1 and e.correlation_id
    assert EventEnvelope.model_validate_json(e.model_dump_json()) == e
    with pytest.raises(ValidationError):
        EventEnvelope(type="PricesUpdated", source="x", payload={})
    with pytest.raises(ValidationError):
        EventEnvelope(type="prices.updated", source="x", payload={}, unexpected=1)  # type: ignore[call-arg]


def test_readyz_reports_failing_dependency() -> None:
    def broken() -> None:
        raise ConnectionError("down")

    async def fine() -> None:
        return None

    app = FastAPI()
    app.include_router(health_router("svc", {"db": broken, "cache": fine}))
    client = TestClient(app)
    assert client.get("/healthz").json() == {"status": "ok", "service": "svc", "checks": {}}
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"] == {"db": "fail: ConnectionError", "cache": "ok"}
