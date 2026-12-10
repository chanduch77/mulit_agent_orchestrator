"""What every database-owning service needs at start-up, in one place.

    rt = ServiceRuntime(settings, migrations_dir=Path(...))
    lifespan: rt.start()  ->  migrations applied, outbox relay running (if SNS is configured)
              await rt.stop()
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import MetaData
from sqlalchemy.orm import Session, sessionmaker

from py_common.background import BackgroundTasks, run_periodic
from py_common.db import make_engine, make_session_factory, ping
from py_common.events import EventEnvelope
from py_common.migrate import OUTBOX_DDL, run_migrations
from py_common.outbox import OutboxRelay, SnsPublisher, add_event, outbox_tables
from py_common.settings import ServiceSettings

log = logging.getLogger(__name__)


class ServiceRuntime:
    def __init__(self, settings: ServiceSettings, migrations_dir: Path,
                 migration_params: Mapping[str, object] | None = None) -> None:
        self.settings = settings
        self.engine = make_engine(settings)
        self.factory: sessionmaker[Session] = make_session_factory(self.engine)
        self.outbox, self.processed = outbox_tables(MetaData())
        self.migrations_dir = migrations_dir
        self.migration_params = {"outbox_ddl": OUTBOX_DDL, **(migration_params or {})}
        self.background = BackgroundTasks()

    def migrate(self) -> list[str]:
        return run_migrations(self.engine, self.migrations_dir, self.migration_params)

    def start(self, *, relay: bool = True) -> None:
        self.migrate()
        if relay and self.settings.sns_topic_arn_prefix:
            publisher = SnsPublisher(self.settings.sns_topic_arn_prefix, self.settings.aws_region,
                                     self.settings.aws_endpoint_url)
            relay_ = OutboxRelay(self.factory, self.outbox, publisher)
            self.background.start(run_periodic("outbox-relay", relay_.publish_pending,
                                               self.settings.outbox_relay_interval_s, self.background.stop))
        elif relay:
            log.warning("SNS_TOPIC_ARN_PREFIX not set: events stay in the outbox unpublished")

    async def stop(self) -> None:
        await self.background.shutdown()
        self.engine.dispose()

    def emit(self, session: Session, event_type: str, payload: dict[str, object]) -> EventEnvelope:
        """Stage an event in the caller's transaction."""
        event = EventEnvelope(type=event_type, source=self.settings.service_name, payload=payload)
        add_event(session, self.outbox, event)
        return event

    def db_ready(self) -> None:
        ping(self.engine)
