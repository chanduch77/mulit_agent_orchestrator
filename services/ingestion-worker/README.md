# ingestion-worker

Phase 2 - scheduled bulk refresh jobs (EventBridge Scheduler -> Fargate task); calls the market-data and fundamentals APIs only.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
