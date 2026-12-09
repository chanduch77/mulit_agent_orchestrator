"""Integration tests against the docker-compose stack (`make up`, then `make test-int`).

* Each service's DB user can work in its own schema and is refused everywhere else.
* An event written to the outbox is relayed to SNS and delivered to the subscribed SQS queue.
* The gateway's traces arrive in Jaeger.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

import boto3
import httpx
import psycopg
import pytest
from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import sessionmaker

from py_common.events import EventEnvelope
from py_common.outbox import OutboxRelay, SnsPublisher, add_event, outbox_tables

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
PG = "host=localhost port=5433 dbname=analyst"
AWS = {"region_name": "us-east-1", "endpoint_url": "http://localhost:4566",
       "aws_access_key_id": "test", "aws_secret_access_key": "test"}


def _env() -> dict[str, str]:
    out = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _conn(user: str, password_key: str) -> psycopg.Connection:
    return psycopg.connect(f"{PG} user={user} password={_env()[password_key]}", autocommit=True)


def test_service_user_confined_to_own_schema() -> None:
    with _conn("svc_market_data", "MARKET_DB_PASSWORD") as market:
        market.execute("DROP TABLE IF EXISTS isolation_probe")
        market.execute("CREATE TABLE isolation_probe (id int)")      # unqualified -> market schema
        schema = market.execute("SELECT table_schema FROM information_schema.tables "
                                "WHERE table_name = 'isolation_probe'").fetchone()
        assert schema == ("market",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            market.execute("CREATE TABLE analytics.should_fail (id int)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            market.execute("CREATE TABLE public.should_fail (id int)")
    with _conn("svc_analytics", "ANALYTICS_DB_PASSWORD") as analytics:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            analytics.execute("SELECT * FROM market.isolation_probe")
    with _conn("svc_market_data", "MARKET_DB_PASSWORD") as market:
        market.execute("DROP TABLE isolation_probe")


def test_outbox_relay_delivers_to_subscribed_queue() -> None:
    env = _env()
    engine = create_engine(
        f"postgresql+psycopg://svc_market_data:{env['MARKET_DB_PASSWORD']}@localhost:5433/analyst",
        connect_args={"options": "-c search_path=market"})
    md = MetaData(schema="market")
    outbox, _ = outbox_tables(md)
    md.create_all(engine, tables=[outbox])
    factory = sessionmaker(engine)

    sqs = boto3.client("sqs", **AWS)
    queue = sqs.get_queue_url(QueueName="analytics-events")["QueueUrl"]
    sqs.purge_queue(QueueUrl=queue)

    marker = str(uuid.uuid4())
    event = EventEnvelope(type="prices.updated", source="market-data", payload={"probe": marker})
    with factory() as s, s.begin():
        add_event(s, outbox, event)

    publisher = SnsPublisher("arn:aws:sns:us-east-1:000000000000:", region="us-east-1",
                             endpoint_url="http://localhost:4566")
    assert OutboxRelay(factory, outbox, publisher).publish_pending() >= 1

    got = None
    deadline = time.time() + 15
    while time.time() < deadline and got is None:
        for m in sqs.receive_message(QueueUrl=queue, WaitTimeSeconds=2).get("Messages", []):
            body = json.loads(m["Body"])
            if body.get("payload", {}).get("probe") == marker:
                got = EventEnvelope.model_validate(body)
            sqs.delete_message(QueueUrl=queue, ReceiptHandle=m["ReceiptHandle"])
    assert got is not None and got.id == event.id and got.type == "prices.updated"
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE market.outbox")


def test_gateway_ready_and_traced() -> None:
    cid = f"inttest-{uuid.uuid4().hex[:12]}"
    r = httpx.get("http://localhost:8000/readyz", timeout=5)
    assert r.status_code == 200 and r.json()["checks"]["redis"] == "ok"
    assert httpx.get("http://localhost:8000/v1/me", headers={"X-Correlation-ID": cid}).status_code == 200
    deadline = time.time() + 20
    while time.time() < deadline:
        params: dict[str, str | int] = {"service": "gateway", "operation": "GET /v1/me", "limit": 20}
        traces = httpx.get("http://localhost:16686/api/traces", params=params).json()["data"]
        if traces:
            return
        time.sleep(1)
    pytest.fail("no gateway trace reached Jaeger")


@pytest.fixture(autouse=True, scope="module")
def _stack_up() -> None:
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")       # LocalStack accepts any credentials
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
    try:
        httpx.get("http://localhost:8000/healthz", timeout=2)
    except httpx.HTTPError:
        pytest.skip("docker-compose stack not running (make up)")
    if not (ROOT / ".env").exists():
        pytest.skip(".env missing (make env)")
