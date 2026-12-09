# agent

Phase 3 - orchestrates the analysis with Claude (tool use): plans, calls the other services as typed tools, streams progress, writes the narrative and assembles the dashboard spec. Schema: `agent`. Publishes `analysis.completed`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
