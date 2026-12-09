# analytics

Phase 2 - deterministic metrics engine (CAGR, TSR, margins, ratios, peer stats) with traceable inputs. Schema: `analytics`. Consumes `prices.updated`, `fundamentals.updated`; publishes `metrics.computed`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
