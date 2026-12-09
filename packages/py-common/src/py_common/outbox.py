"""Transactional outbox + idempotent consumption.

Publishing: write the event row in the *same* DB transaction as the business change
(`add_event`). A relay (`OutboxRelay.publish_pending`) later sends unpublished rows to SNS and marks
them published. A crash between the two simply re-sends - so consumers must be idempotent.

Consuming: `IdempotentConsumer` records each handled event id in `processed_events` inside the
handler's transaction; a redelivered event is skipped.

Tables live in the owning service's schema; services add them to their Alembic migrations with
`outbox_tables(metadata)`.
"""
from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Index,
    MetaData,
    String,
    Table,
    Uuid,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from py_common.events import EventEnvelope

log = logging.getLogger(__name__)

_JSON = JSON().with_variant(JSONB(), "postgresql")


def outbox_tables(metadata: MetaData) -> tuple[Table, Table]:
    """(outbox, processed_events) bound to `metadata` (whose schema is the service schema)."""
    outbox = Table(
        "outbox", metadata,
        Column("id", Uuid, primary_key=True),
        Column("event_type", String(200), nullable=False),
        Column("payload", _JSON, nullable=False),          # the full envelope
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("published_at", DateTime(timezone=True), nullable=True),
        Index("ix_outbox_unpublished", "created_at", postgresql_where="published_at IS NULL"),
    )
    processed = Table(
        "processed_events", metadata,
        Column("event_id", Uuid, primary_key=True),
        Column("event_type", String(200), nullable=False),
        Column("processed_at", DateTime(timezone=True), nullable=False),
    )
    return outbox, processed


def add_event(session: Session, outbox: Table, event: EventEnvelope) -> None:
    """Stage an event in the caller's transaction (commits or rolls back with the business data)."""
    session.execute(insert(outbox).values(
        id=event.id, event_type=event.type, payload=json.loads(event.model_dump_json()),
        created_at=event.occurred_at, published_at=None,
    ))


class Publisher(Protocol):
    def publish(self, event: EventEnvelope) -> None: ...


class SnsPublisher:
    """Publishes to one SNS topic per event type: topic ARN = f'{prefix}{type with . -> -}'."""

    def __init__(self, topic_arn_prefix: str, region: str | None = None, endpoint_url: str | None = None):
        import boto3

        self.client = boto3.client("sns", region_name=region, endpoint_url=endpoint_url)
        self.prefix = topic_arn_prefix

    def publish(self, event: EventEnvelope) -> None:
        self.client.publish(
            TopicArn=f"{self.prefix}{event.type.replace('.', '-')}",
            Message=event.model_dump_json(),
            MessageAttributes={
                "event_type": {"DataType": "String", "StringValue": event.type},
                "correlation_id": {"DataType": "String", "StringValue": event.correlation_id},
            },
        )


class OutboxRelay:
    def __init__(self, factory: sessionmaker[Session], outbox: Table, publisher: Publisher, batch: int = 100):
        self.factory, self.outbox, self.publisher, self.batch = factory, outbox, publisher, batch

    def publish_pending(self) -> int:
        """Send up to `batch` unpublished events in creation order. Safe with several relays running
        (rows are locked with SKIP LOCKED on Postgres). Returns how many were published."""
        sent = 0
        with self.factory() as session, session.begin():
            q = (select(self.outbox.c.id, self.outbox.c.payload)
                 .where(self.outbox.c.published_at.is_(None))
                 .order_by(self.outbox.c.created_at)
                 .limit(self.batch))
            if session.bind is not None and session.bind.dialect.name == "postgresql":
                q = q.with_for_update(skip_locked=True)
            for row in session.execute(q):
                event = EventEnvelope.model_validate(row.payload)
                self.publisher.publish(event)   # a failure rolls back -> retried next run
                session.execute(update(self.outbox).where(self.outbox.c.id == row.id)
                                .values(published_at=datetime.now(UTC)))
                sent += 1
        return sent


class IdempotentConsumer:
    """Wrap a handler so each event id is processed at most once (dedupe table + same transaction)."""

    def __init__(self, factory: sessionmaker[Session], processed: Table):
        self.factory, self.processed = factory, processed

    def handle(self, raw: str | dict[str, Any], handler: Callable[[Session, EventEnvelope], None]) -> bool:
        """Returns True if handled now, False if it was a duplicate."""
        event = (EventEnvelope.model_validate_json(raw) if isinstance(raw, str)
                 else EventEnvelope.model_validate(raw))
        with self.factory() as session, session.begin():
            values = {"event_id": event.id, "event_type": event.type, "processed_at": datetime.now(UTC)}
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect == "postgresql":
                stmt = pg_insert(self.processed).values(**values).on_conflict_do_nothing()
                inserted = session.execute(stmt).rowcount == 1  # type: ignore[attr-defined]
            else:
                exists = session.execute(select(self.processed.c.event_id)
                                         .where(self.processed.c.event_id == event.id)).first()
                inserted = exists is None
                if inserted:
                    session.execute(insert(self.processed).values(**values))
            if not inserted:
                log.info("duplicate event skipped",
                         extra={"event_id": str(event.id), "event_type": event.type})
                return False
            handler(session, event)
        return True


def new_event_id() -> uuid.UUID:
    return uuid.uuid4()
