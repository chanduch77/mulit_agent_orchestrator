# fundamentals

Phase 2 - financial facts and filings from SEC EDGAR and FMP; raw documents in S3; filing text extraction. Schema: `fundamentals`. Publishes `fundamentals.updated`, `filing.added`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
