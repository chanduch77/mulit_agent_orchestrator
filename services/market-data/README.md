# market-data

Phase 2 - companies/reference data, daily prices (partitioned), corporate actions, live quotes (Redis); FMP / EDGAR tickers / FRED adapters behind `DataProvider`. Schema: `market`. Publishes `prices.updated`, `company.added`.

Not built yet - see docs/PROJECT_SPEC.md. Each service gets its own folder, Dockerfile, OpenAPI contract in contracts/, Alembic migrations, tests, /healthz + /readyz, CI job, and its own DB user and schema (already created locally by infra/postgres/init).
