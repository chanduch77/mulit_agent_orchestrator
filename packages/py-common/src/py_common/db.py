"""SQLAlchemy engine and sessions pinned to the service's own schema.

Each service connects with its own DB user whose rights cover only its schema; search_path is set
to that schema so unqualified table names can never resolve into another service's data.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from py_common.settings import ServiceSettings

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def make_engine(settings: ServiceSettings, **kwargs: object) -> Engine:
    url = settings.resolved_database_url
    if url is None:
        raise RuntimeError("No database configured: set DATABASE_URL (local) or DB_SECRET_ARN (AWS)")
    connect_args: dict[str, object] = {}
    if settings.db_schema:
        if not _SCHEMA_RE.match(settings.db_schema):
            raise ValueError(f"invalid schema name: {settings.db_schema!r}")
        connect_args["options"] = f"-c search_path={settings.db_schema}"
    engine = create_engine(url, pool_pre_ping=True, connect_args=connect_args, **kwargs)
    try:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        SQLAlchemyInstrumentor().instrument(engine=engine)  # type: ignore[no-untyped-call]
    except Exception:  # noqa: BLE001,S110 - tracing must never block the DB
        pass
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def transaction(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Session in one transaction: commit on success, roll back on error."""
    with factory() as session, session.begin():
        yield session


def ping(engine: Engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
