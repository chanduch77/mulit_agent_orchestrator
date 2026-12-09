# dashboard

Phase 4 - validates and stores dashboard specs and saved analyses; serves panel data to the UI. Schema: `dashboard`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
