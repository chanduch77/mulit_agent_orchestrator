"""Outbox + idempotent consumer on SQLite (logic); the Postgres/SNS path is in tests/integration."""
from __future__ import annotations

from sqlalchemy import MetaData, Table, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from py_common.events import EventEnvelope
from py_common.outbox import IdempotentConsumer, OutboxRelay, add_event, outbox_tables


class ListPublisher:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[EventEnvelope] = []
        self.fail = fail

    def publish(self, event: EventEnvelope) -> None:
        if self.fail:
            raise ConnectionError("sns down")
        self.sent.append(event)


def _setup() -> tuple[sessionmaker[Session], Table, Table]:
    engine = create_engine("sqlite://")
    md = MetaData()
    outbox, processed = outbox_tables(md)
    md.create_all(engine)
    return sessionmaker(engine), outbox, processed


def test_event_commits_with_transaction_and_relay_publishes_once() -> None:
    factory, outbox, _ = _setup()
    e1 = EventEnvelope(type="prices.updated", source="market-data", payload={"company_ids": [1]})
    e2 = EventEnvelope(type="company.added", source="market-data", payload={"company_id": 2})
    with factory() as s, s.begin():
        add_event(s, outbox, e1)
        add_event(s, outbox, e2)

    pub = ListPublisher()
    relay = OutboxRelay(factory, outbox, pub)
    assert relay.publish_pending() == 2
    assert [e.id for e in pub.sent] == [e1.id, e2.id]
    assert relay.publish_pending() == 0          # already marked published


def test_rolled_back_transaction_leaves_no_event() -> None:
    factory, outbox, _ = _setup()
    e = EventEnvelope(type="prices.updated", source="market-data", payload={})
    try:
        with factory() as s, s.begin():
            add_event(s, outbox, e)
            raise RuntimeError("business write failed")
    except RuntimeError:
        pass
    with factory() as s:
        assert s.execute(select(func.count()).select_from(outbox)).scalar_one() == 0


def test_publish_failure_keeps_event_pending() -> None:
    factory, outbox, _ = _setup()
    with factory() as s, s.begin():
        add_event(s, outbox, EventEnvelope(type="prices.updated", source="m", payload={}))
    try:
        OutboxRelay(factory, outbox, ListPublisher(fail=True)).publish_pending()
    except ConnectionError:
        pass
    pub = ListPublisher()
    assert OutboxRelay(factory, outbox, pub).publish_pending() == 1


def test_consumer_dedupes_redelivered_events() -> None:
    factory, _, processed = _setup()
    seen: list[str] = []
    consumer = IdempotentConsumer(factory, processed)
    e = EventEnvelope(type="metrics.computed", source="analytics", payload={"n": 1})
    raw = e.model_dump_json()
    assert consumer.handle(raw, lambda s, ev: seen.append(ev.type)) is True
    assert consumer.handle(raw, lambda s, ev: seen.append(ev.type)) is False
    assert seen == ["metrics.computed"]


def test_failed_handler_is_retried_later() -> None:
    factory, _, processed = _setup()
    consumer = IdempotentConsumer(factory, processed)
    e = EventEnvelope(type="metrics.computed", source="analytics", payload={})

    def boom(s: Session, ev: EventEnvelope) -> None:
        raise ValueError("transient")

    try:
        consumer.handle(e.model_dump(mode="json"), boom)
    except ValueError:
        pass
    assert consumer.handle(e.model_dump(mode="json"), lambda s, ev: None) is True  # not marked processed
