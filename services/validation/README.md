# validation

Phase 2 - data-quality checks (cross-source, stale, missing period, split sanity, outliers). Schema: `validation`. Consumes `metrics.computed`; publishes `validation.completed`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
