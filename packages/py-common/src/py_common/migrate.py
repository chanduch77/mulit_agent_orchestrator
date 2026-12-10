"""Forward-only SQL migrations, one directory per service.

Files are named `NNN_description.sql` and applied in order, each in its own transaction, and
recorded in `schema_migrations` inside the service's own schema (search_path is pinned by
`make_engine`). `{{name}}` placeholders are substituted from `params`, e.g. the
embedding dimension of the documents service. Applied files must never be edited: add a new one.
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import Engine, text

log = logging.getLogger(__name__)
_NAME_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


def migration_files(directory: Path) -> list[Path]:
    files = sorted(p for p in directory.iterdir() if _NAME_RE.match(p.name))
    versions = [p.name[:3] for p in files]
    if len(versions) != len(set(versions)):
        raise ValueError(f"duplicate migration version in {directory}")
    return files


_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


def render(sql: str, params: Mapping[str, object]) -> str:
    """Replace {{name}} placeholders (dollar-quoted SQL such as DO $$ ... $$ is left alone)."""
    def sub(m: re.Match[str]) -> str:
        if m.group(1) not in params:
            raise KeyError(f"migration placeholder {{{{{m.group(1)}}}}} has no value")
        return str(params[m.group(1)])
    return _PLACEHOLDER_RE.sub(sub, sql)


def run_migrations(engine: Engine, directory: Path, params: Mapping[str, object] | None = None) -> list[str]:
    """Apply pending migrations; returns the names applied now. Safe to call on every start-up:
    a Postgres advisory lock stops two replicas migrating at once."""
    applied_now: list[str] = []
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
    for path in migration_files(directory):
        sql = render(path.read_text(), params or {})
        checksum = hashlib.sha256(sql.encode()).hexdigest()
        with engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(current_schema()))"))
            row = conn.execute(text("SELECT checksum FROM schema_migrations WHERE version = :v"),
                               {"v": path.name[:3]}).first()
            if row is not None:
                if row.checksum != checksum:
                    log.warning("applied migration changed on disk", extra={"migration": path.name})
                continue
            # raw DBAPI cursor, no parameters: '%' in SQL (e.g. format('%L')) is not a placeholder
            cur = conn.connection.cursor()
            try:
                cur.execute(sql)
            finally:
                cur.close()
            conn.execute(text("INSERT INTO schema_migrations (version, name, checksum) VALUES (:v, :n, :c)"),
                         {"v": path.name[:3], "n": path.name, "c": checksum})
            applied_now.append(path.name)
            log.info("migration applied", extra={"migration": path.name})
    return applied_now


OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS outbox (
  id           UUID PRIMARY KEY,
  event_type   VARCHAR(200) NOT NULL,
  payload      JSONB NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL,
  published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_outbox_unpublished ON outbox (created_at) WHERE published_at IS NULL;
CREATE TABLE IF NOT EXISTS processed_events (
  event_id     UUID PRIMARY KEY,
  event_type   VARCHAR(200) NOT NULL,
  processed_at TIMESTAMPTZ NOT NULL
);
"""
"""DDL matching `outbox.outbox_tables`; services pass it as the {{outbox_ddl}} placeholder."""
