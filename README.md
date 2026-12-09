# AI Financial Analyst

You type a prompt such as *"Compare 5-year TSR and revenue CAGR for US big tech vs Indian IT"*.
An AI agent then plans the analysis, fetches the data, computes and validates every number in
tested Python, and builds interactive dashboards with a written explanation.

**Spec:** [docs/PROJECT_SPEC.md](docs/PROJECT_SPEC.md) · **Status:** Phase 1 (foundation) done.
The earlier Streamlit + DuckDB tool lives in [prototype/](prototype/) for reference.

## Run it locally

Requires Docker and [uv](https://docs.astral.sh/uv/).

```bash
make setup        # Python 3.12 workspace + dev tools
make up           # writes .env with random local passwords, starts the stack
make test         # unit + contract tests
make test-int     # integration tests against the running stack
make lint         # ruff + mypy (strict)
```

| URL | What |
|---|---|
| http://localhost:8000/docs | Gateway API (Swagger UI) |
| http://localhost:8000/readyz | Gateway readiness (checks Redis) |
| http://localhost:8000/v1/stream/demo | Server-Sent Events demo (agent progress stream in phase 3) |
| http://localhost:16686 | Jaeger: traces from every request |
| localhost:5433 | Postgres 16 (one schema + one login role per service) |
| localhost:4566 | LocalStack: SNS topics and SQS queues (+ DLQs) for the event flow |

Try the stream with `curl -N "localhost:8000/v1/stream/demo?steps=5"`, then find the trace in
Jaeger under service `gateway`.

## Layout

```
apps/web/                 Next.js frontend (phase 4)
services/gateway/         public entry point: auth, rate limit, SSE (phase 1 skeleton)
services/<other>/         agent, market-data, fundamentals, analytics, validation,
                          dashboard, ingestion-worker (phases 2-4; README stubs)
packages/py-common/       shared Python: settings, JSON logs, OTel, correlation ids,
                          DB per schema, outbox + idempotent consumer, resilient HTTP, health
packages/ui/              design system (phase 4)
contracts/                OpenAPI + event JSON Schemas (generated; CI checks they're current)
infra/                    local postgres/localstack/otel config; CDK in phase 6
prototype/                previous Streamlit/DuckDB prototype
```

## Phase 1 foundations

- **Config** comes from environment variables. The database URL is read from `DATABASE_URL`
  locally, or from the Secrets Manager secret in `DB_SECRET_ARN` on AWS (TLS required).
  There are no `if env == ...` branches in the code.
- **Data ownership:** each service has its own Postgres schema and login role. Its
  `search_path` is pinned to that schema, and an integration test proves it can't read or
  create tables anywhere else.
- **Events** are delivered reliably through a transactional outbox:
  1. Each event is written in the same transaction as the business change.
  2. A relay publishes it to SNS.
  3. SNS fans it out to one SQS queue per consumer, each with a dead-letter queue.
  4. Consumers skip duplicates by event id.

  The integration test covers the full path from Postgres through SNS to SQS.
- **Sync calls** between services go through `py_common.http.ServiceClient`, which provides:
  - timeouts;
  - retries with jittered exponential backoff (idempotent methods only);
  - a circuit breaker;
  - correlation-id propagation.
- **Observability:**
  - Logs are structured JSON with the service name, correlation id and trace/span ids, and
    secrets are redacted.
  - OpenTelemetry sends OTLP to a collector: Jaeger locally, X-Ray and CloudWatch on AWS
    (phase 6).
- **Gateway:**
  - Cognito JWT checks (RS256 keys from the user pool, plus issuer, client and token-use
    checks).
  - A local-only auth bypass, which settings refuse outside local and test.
  - A Redis rate limiter shared across replicas.
  - CORS, an SSE stream, and `/healthz` and `/readyz` endpoints.
- **CI** (`.github/workflows/ci.yml`):
  - lint, strict mypy, and a check that the contracts are up to date;
  - gitleaks secret scanning;
  - tests per package, which run only when that package changed;
  - a Docker build, and integration tests against the compose stack.

## Not in Phase 1

Data providers, metrics, the agent, the frontend and AWS infrastructure come in phases 2–6
(see the spec). Missing credentials are listed in `.env.example` as `<<PLACEHOLDER>>`.
