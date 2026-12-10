# AI Financial Analyst — Project Spec

## What we are building
A production-grade web app that replaces the work of a financial/business analyst.
A user types a prompt (e.g. "Compare 5-year TSR and revenue CAGR for US big tech vs Indian IT"),
and an AI agent:
1. Plans the analysis (which companies, peers, metrics, time windows).
2. Fetches live and historical data.
3. Calculates the metrics in tested Python code.
4. Validates the data (cross-source checks, staleness, outliers).
5. Produces multiple interactive dashboards (Tableau-style) plus a written explanation.

No Streamlit. **Microservices backend** + custom, premium, animated React frontend (see "Frontend & UI").

## Non-negotiable design rules
1. **The LLM never does arithmetic.** It decides *what* to analyse; every number comes from the metrics engine (Python, unit-tested).
2. **The LLM outputs a dashboard spec (JSON), never code.** The frontend renders the spec with a charting library. Nothing the model writes is executed.
3. **Every number is validated and traceable.** Each value stored with its source and source reference; each chart carries a data-quality badge.
4. **Licensed data only in production.** yfinance is allowed for local prototyping only (Yahoo's terms are personal-use only).
5. **All persistent data lives in AWS RDS for PostgreSQL**, one schema per service.
6. **Services own their data.** No service reads or writes another service's schema; it calls that service's API or reacts to its events.
7. **The UI is a product, not an afterthought.** It must feel as polished as Linear, Stripe or Vercel: smooth 60fps motion, crisp typography, instant feedback.

## Tech stack
| Layer | Choice |
|---|---|
| Services | Python 3.12, FastAPI, Pydantic v2 (one container per service) |
| Service-to-service (sync) | REST/JSON with OpenAPI contracts; generated typed clients |
| Service-to-service (async) | Events on Amazon SNS → SQS queues (LocalStack in local dev); transactional outbox |
| Browser ↔ backend | API gateway service: REST + Server-Sent Events (agent progress) + WebSocket (live quotes) |
| DB access | SQLAlchemy 2.0 + Alembic (migrations per service), psycopg 3 |
| Database | **AWS RDS for PostgreSQL 16**, schema + DB user per service (local dev: Docker `postgres:16`) |
| Cache (live quotes) | Redis (AWS ElastiCache in prod) |
| Agent / LLM | Claude via Amazon Bedrock, tool use (Anthropic API key acceptable for local dev) |
| Frontend | Next.js (App Router) + TypeScript — full stack in "Frontend & UI" |
| Observability | OpenTelemetry traces/metrics/logs → AWS X-Ray + CloudWatch; correlation id on every request and event |
| Tests | pytest + contract tests per service; Vitest + Playwright (frontend) |

## Microservices architecture

### Services
| Service | Owns (schema) | Responsibility | Publishes events |
|---|---|---|---|
| `gateway` | — | Single public entry point. Cognito JWT auth, rate limiting, routing, SSE + WebSocket fan-out to browsers | — |
| `agent` | `agent` | Orchestrates the analysis with Claude: plans, calls other services as tools, writes narrative, assembles dashboard spec | `analysis.completed` |
| `market-data` | `market` | Companies/reference data, prices, live quotes (Redis), corporate actions; provider adapters (FMP, EDGAR tickers, FRED) | `prices.updated`, `company.added` |
| `fundamentals` | `fundamentals` | Financial facts and filings (SEC EDGAR, FMP); raw documents in S3; filing text extraction | `fundamentals.updated`, `filing.added` |
| `analytics` | `analytics` | Deterministic metrics engine: CAGR, TSR, margins, ratios, peer stats | `metrics.computed` |
| `validation` | `validation` | Data-quality checks, quality status per metric/company | `validation.completed` |
| `dashboard` | `dashboard` | Validates and stores dashboard specs and saved analyses; serves panel data to the UI | — |
| `ingestion-worker` | — | Scheduled bulk refresh jobs (calls market-data / fundamentals APIs) | — |

Keep it to these services. Do not split further without a clear reason (each extra service adds deployment, network and debugging cost).

### Event flow
`prices.updated` / `fundamentals.updated` → `analytics` recomputes affected metrics → `metrics.computed` → `validation` re-checks → `validation.completed` → `gateway` pushes refresh notices to open dashboards.

### Rules
- Each service: own folder, Dockerfile, OpenAPI spec, Alembic migrations, tests, health (`/healthz`) and readiness (`/readyz`) endpoints, and its own CI job.
- Each service connects to RDS with its own DB user that only has rights on its own schema.
- Cross-service ids (e.g. `company_id`) are plain columns — **no foreign keys across schemas**.
- Events are published via a transactional outbox table in the publishing service; consumers are idempotent (dedupe on event id).
- Timeouts, retries with backoff, and circuit breakers on every sync call. The agent degrades gracefully if a service is down (says which data is missing).
- Contracts live in `contracts/` (OpenAPI + event JSON Schemas); breaking changes need a new version.

### Repo layout (monorepo)
```
apps/web/                 # Next.js frontend
services/gateway/
services/agent/
services/market-data/
services/fundamentals/
services/analytics/
services/validation/
services/dashboard/
services/ingestion-worker/
packages/py-common/       # logging, OTel, auth, outbox, DB helpers (shared Python lib)
packages/ui/              # design system components (shared TS)
contracts/                # OpenAPI specs + event schemas
infra/                    # AWS CDK (Python)
docker-compose.yml        # all services + postgres + redis + localstack
```

## Data sources
| Source | Use | Notes |
|---|---|---|
| Financial Modeling Prep (FMP) | Live quotes, price history, fundamentals, global tickers | Paid plan with commercial licence for production. Key in `FMP_API_KEY` |
| SEC EDGAR (data.sec.gov) | US filings (10-K/10-Q), XBRL company facts; cross-check source | Free, no key. Must send `User-Agent: "<name> <email>"`, ≤10 req/s |
| FRED | Benchmarks (SP500), CPI, rates | Free key in `FRED_API_KEY` |
| yfinance | Local prototyping only | Never in production code paths |

Wrap every source behind a common `DataProvider` interface so providers can be swapped.

## Database: AWS RDS for PostgreSQL

### RDS setup requirements
- Engine: PostgreSQL 16, in **private subnets** (no public access); only the app's security group may connect on 5432.
- Production: Multi-AZ, storage autoscaling, encryption at rest (KMS), automated backups with point-in-time recovery (≥7 days), Performance Insights on.
- Connections: from ECS through **RDS Proxy** (connection pooling); TLS required (`sslmode=require`).
- Credentials: stored in **AWS Secrets Manager** with rotation; app reads `DB_SECRET_ARN` at startup. Never hard-code credentials. Local dev uses `DATABASE_URL` from `.env`.
- Schema changes only through Alembic migrations.
- Note: RDS does not support TimescaleDB — use native range partitioning for large time-series tables.

### Schema ownership
The DDL below is the logical model. Each table lives in its owning service's schema, and each service runs its own Alembic migrations:
| Schema (service) | Tables |
|---|---|
| `market` (market-data) | companies, peer_groups, peer_group_members, daily_prices, corporate_actions |
| `fundamentals` | financial_facts, filings |
| `analytics` | metrics |
| `validation` | validation_results |
| `agent` | analysis_sessions, tool_calls |
| `dashboard` | saved dashboards / specs (add `dashboards` table: id, session_id, user_id, spec JSONB, title, created_at, updated_at) |
| each publishing service | `outbox` (id UUID, event_type, payload JSONB, created_at, published_at) |
| ingestion-worker | uses `market.ingestion_runs` via the market-data API |

Where a `REFERENCES` clause below points to a table in **another** schema, drop the foreign key and keep the plain id column.

### Schema (create via Alembic)
```sql
CREATE TABLE companies (
  id              BIGSERIAL PRIMARY KEY,
  ticker          TEXT NOT NULL,
  exchange        TEXT NOT NULL,           -- e.g. NASDAQ, NYSE, NSE
  name            TEXT NOT NULL,
  cik             INTEGER,                 -- SEC id, US only
  country         TEXT,
  sector          TEXT,
  industry        TEXT,
  currency        CHAR(3) NOT NULL,
  fiscal_year_end_month SMALLINT,
  is_active       BOOLEAN NOT NULL DEFAULT TRUE,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (ticker, exchange)
);

CREATE TABLE peer_groups (
  id          BIGSERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,         -- e.g. "US Big Tech", "Indian IT"
  description TEXT
);
CREATE TABLE peer_group_members (
  group_id    BIGINT REFERENCES peer_groups(id) ON DELETE CASCADE,
  company_id  BIGINT REFERENCES companies(id) ON DELETE CASCADE,
  PRIMARY KEY (group_id, company_id)
);

-- Daily prices, partitioned by year
CREATE TABLE daily_prices (
  company_id  BIGINT NOT NULL REFERENCES companies(id),
  trade_date  DATE   NOT NULL,
  open        NUMERIC(20,6),
  high        NUMERIC(20,6),
  low         NUMERIC(20,6),
  close       NUMERIC(20,6) NOT NULL,
  adj_close   NUMERIC(20,6) NOT NULL,      -- split + dividend adjusted (for TSR)
  volume      BIGINT,
  source      TEXT NOT NULL,
  ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, trade_date, source)
) PARTITION BY RANGE (trade_date);
-- create yearly partitions (e.g. daily_prices_2015 ... daily_prices_2027) in the migration,
-- plus a job that creates next year's partition each December.

CREATE TABLE corporate_actions (
  id          BIGSERIAL PRIMARY KEY,
  company_id  BIGINT NOT NULL REFERENCES companies(id),
  action_date DATE NOT NULL,
  action_type TEXT NOT NULL CHECK (action_type IN ('dividend','split')),
  value       NUMERIC(20,6) NOT NULL,      -- dividend per share, or split ratio
  source      TEXT NOT NULL,
  UNIQUE (company_id, action_date, action_type, source)
);

-- Fundamentals in long format: one row per reported number
CREATE TABLE financial_facts (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT NOT NULL REFERENCES companies(id),
  metric        TEXT NOT NULL,             -- revenue, net_income, eps_diluted, total_assets, ...
  period_type   TEXT NOT NULL CHECK (period_type IN ('FY','Q')),
  fiscal_year   SMALLINT NOT NULL,
  fiscal_period TEXT NOT NULL,             -- FY, Q1..Q4
  period_start  DATE,
  period_end    DATE NOT NULL,
  value         NUMERIC(24,6) NOT NULL,
  unit          TEXT NOT NULL,             -- USD, INR, USD/shares
  source        TEXT NOT NULL,             -- sec_edgar, fmp
  source_ref    TEXT,                      -- accession number or URL
  filed_at      DATE,
  is_restated   BOOLEAN NOT NULL DEFAULT FALSE,
  ingested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (company_id, metric, period_type, period_end, source)
);
CREATE INDEX ON financial_facts (company_id, metric, period_end);

CREATE TABLE filings (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT NOT NULL REFERENCES companies(id),
  form_type     TEXT NOT NULL,             -- 10-K, 10-Q, annual_report
  period_end    DATE,
  filed_at      DATE NOT NULL,
  accession_no  TEXT,
  url           TEXT NOT NULL,
  s3_key        TEXT,                      -- raw document stored in S3
  UNIQUE (company_id, form_type, filed_at)
);

-- Calculated metrics (output of the metrics engine)
CREATE TABLE metrics (
  id             BIGSERIAL PRIMARY KEY,
  company_id     BIGINT NOT NULL REFERENCES companies(id),
  metric         TEXT NOT NULL,            -- tsr_cagr, price_cagr, revenue_cagr, eps_cagr, ...
  window_years   SMALLINT NOT NULL,        -- 3, 5, 10
  as_of_date     DATE NOT NULL,
  value          NUMERIC(20,8),            -- NULL if not computable
  inputs         JSONB NOT NULL,           -- start/end values + dates + fact ids used
  quality_status TEXT NOT NULL CHECK (quality_status IN ('ok','warning','fail')),
  computed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (company_id, metric, window_years, as_of_date)
);

CREATE TABLE validation_results (
  id          BIGSERIAL PRIMARY KEY,
  run_id      UUID NOT NULL,
  company_id  BIGINT REFERENCES companies(id),
  check_name  TEXT NOT NULL,               -- cross_source, stale, missing_period, split_error, outlier
  severity    TEXT NOT NULL CHECK (severity IN ('info','warning','fail')),
  metric      TEXT,
  period_end  DATE,
  details     JSONB NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Agent audit trail
CREATE TABLE analysis_sessions (
  id             UUID PRIMARY KEY,
  user_id        TEXT NOT NULL,
  prompt         TEXT NOT NULL,
  plan           JSONB,
  dashboard_spec JSONB,
  narrative      TEXT,
  status         TEXT NOT NULL,            -- running, done, failed
  model          TEXT,
  input_tokens   INTEGER,
  output_tokens  INTEGER,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE tool_calls (
  id          BIGSERIAL PRIMARY KEY,
  session_id  UUID NOT NULL REFERENCES analysis_sessions(id) ON DELETE CASCADE,
  tool_name   TEXT NOT NULL,
  input       JSONB NOT NULL,
  output_summary JSONB,
  duration_ms INTEGER,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ingestion_runs (
  id           BIGSERIAL PRIMARY KEY,
  source       TEXT NOT NULL,
  started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at  TIMESTAMPTZ,
  status       TEXT NOT NULL,              -- running, ok, partial, failed
  rows_written INTEGER DEFAULT 0,
  error        TEXT
);
```

## Agent tools
The agent (Claude, tool use) may only call these. Each tool is a typed wrapper (Pydantic input/output) around an HTTP call to the owning service.
| Tool | Service | Does |
|---|---|---|
| `resolve_companies` | market-data | Turn names / sectors / peer groups into company ids (DB lookup, then provider search) |
| `get_prices` | market-data | Price history + latest quote; fetches and stores missing ranges; live quote via Redis (TTL 60s) |
| `get_fundamentals` | fundamentals | Financial facts per metric/period; fetch + store if missing |
| `compute_metrics` | analytics | CAGR, TSR, margins, growth, ratios — deterministic |
| `validate_data` | validation | Runs checks, returns quality status per metric/company |
| `read_filings` | fundamentals | 10-K / annual report text sections for the narrative (cached in S3) |
| `build_dashboard` | dashboard | Validates, stores and returns the dashboard spec JSON (schema below) |

The agent streams each step (plan, tool call started/finished, partial narrative) to the gateway as events so the UI can animate progress live.

Formulas: `CAGR = (end / start) ** (1 / years) - 1` (undefined if start ≤ 0 or end ≤ 0).
`TSR CAGR` = CAGR of dividend-adjusted close. Use actual elapsed days / 365.25 for `years`.

## Dashboard spec (JSON the agent returns)
Define as a Pydantic model + JSON Schema shared with the frontend. Reject invalid specs.
```json
{
  "title": "US Big Tech vs Indian IT — 5-year view",
  "summary": "Short narrative...",
  "dashboards": [
    {
      "id": "overview",
      "title": "Growth vs shareholder return",
      "panels": [
        {"type": "kpi", "metric": "tsr_cagr", "window_years": 5, "company_ids": [1,2,3]},
        {"type": "scatter", "x": "revenue_cagr_5y", "y": "tsr_cagr_5y", "group_by": "peer_group"},
        {"type": "bar", "metric": "tsr_cagr", "window_years": 5, "sort": "desc"},
        {"type": "line", "series": "adj_close_indexed", "start": "2021-01-01"},
        {"type": "table", "columns": ["ticker","revenue_cagr_5y","eps_cagr_5y","tsr_cagr_5y","quality"]}
      ]
    }
  ],
  "quality": {"status": "warning", "issues": ["MSFT revenue differs 1.4% between FMP and SEC"]},
  "sources": ["fmp", "sec_edgar"]
}
```
Panels reference metric ids only; the frontend fetches values from the API — the model never embeds numbers in the spec.

## Frontend & UI

> **Superseded in detail by [FRONTEND_SPEC.md](FRONTEND_SPEC.md)** — tokens, components, motion, screens and budgets there win wherever they differ from this summary.

Goal: the best-looking financial analytics UI in the industry — think Linear's polish, Stripe's clarity and a Bloomberg terminal's density, with fluid motion everywhere. Dark theme first, light theme equally polished.

### Stack (latest stable versions)
| Need | Choice |
|---|---|
| Framework | Next.js (App Router, React Server Components), TypeScript strict |
| Styling | Tailwind CSS + CSS variables as design tokens |
| Components | shadcn/ui on Radix primitives (accessible), restyled to our design system in `packages/ui` |
| Motion | Motion (formerly Framer Motion) for layout, shared-element and page transitions; spring physics |
| Charts | Apache ECharts (canvas/WebGL, smooth animated transitions, handles large series); visx for bespoke charts |
| Tables | TanStack Table + TanStack Virtual (100k rows at 60fps) |
| Dashboard grid | react-grid-layout (drag, resize, rearrange panels) |
| Data fetching | TanStack Query; SSE for agent stream; WebSocket for live ticks |
| Command palette | cmdk (⌘K) |
| 3D / hero visuals (landing only) | React Three Fiber — subtle, GPU-light; never on dashboards |
| Icons / fonts | Lucide icons; Geist or Inter for UI, JetBrains Mono / Geist Mono with tabular numbers for figures |

### Design system
- Tokens for color, spacing (4px grid), radius, shadow, motion durations/easings — defined once, used everywhere. No hard-coded values.
- Deep near-black background with layered surfaces, soft 1px borders, restrained accent color; gains/losses use accessible green/red **plus** ▲/▼ icons (never color alone).
- Typography: large, confident headings; all numbers in tabular monospace so columns don't jiggle.
- Subtle glass/blur only on overlays (command palette, modals) — not on data surfaces.

### Signature motion moments
- **Prompt bar:** large centered command bar on the home screen; on submit it glides to the top and the workspace unfolds (shared layout animation).
- **Agent activity stream:** live timeline of the agent's steps — each tool call appears with a spinner, then checks off; data sources light up as they're used.
- **Dashboards materialise:** panels fade/scale in one after another; charts draw their lines and grow their bars; KPI numbers count up to their values.
- **Live ticker:** prices flash green/red briefly when they change.
- **Drill-down:** clicking a company in any chart smoothly expands into its detail view (shared-element transition), back button reverses it.
- **Skeletons** with gentle shimmer while loading — never blank screens or layout jumps.
- Micro-interactions on hover/press for every interactive element.

### Screens
1. **Home** — prompt bar, example prompts, recent analyses, market pulse strip.
2. **Analysis workspace** — left: agent activity stream; center: tabbed dashboards on a rearrangeable grid; right: narrative insights + data-quality panel (badges, issues, source links).
3. **Company detail** — price/TSR chart, fundamentals with CAGR overlays, filings, peers.
4. **Compare** — side-by-side companies or peer groups, column by column, with differences highlighted.
5. **Saved analyses** — history, re-run with fresh data, share link.
6. **Data quality explorer** — all validation results, filterable, each traceable to sources.

### Quality bar
- 60fps animations; animate only `transform` and `opacity`; respect `prefers-reduced-motion` (fall back to fades).
- Core Web Vitals: LCP < 2.5s, INP < 200ms, CLS < 0.1. Code-split charts and 3D.
- WCAG 2.2 AA: keyboard navigation everywhere, visible focus rings, screen-reader labels and data-table fallbacks for every chart.
- Fully responsive: desktop-first workspace, usable tablet and phone layouts.
- Every chart: hover tooltips, legend toggles, zoom/brush on time series, export to PNG/CSV.
- Storybook for every component in `packages/ui`, with visual regression tests (Playwright screenshots).

## Validation rules
- Cross-source: vendor vs SEC value differs > 1% → warning; > 5% → fail.
- Stale: latest price older than 2 trading days, or fundamentals older than the latest expected filing → warning.
- Missing periods in the requested window → warning (fail if CAGR endpoints missing).
- Fiscal-year mismatch between compared companies → info note in narrative.
- Split/dividend sanity: adjusted vs unadjusted ratio jumps without a corporate action → fail.
- Outliers: YoY change > 300% → warning, requires narrative explanation.
- Every metric row stores `inputs` so any number can be traced to its source facts.

## AWS deployment
| Need | Service |
|---|---|
| Frontend | Amplify Hosting (Next.js SSR) with CloudFront |
| Services | One **ECS Fargate service per microservice**, in private subnets; only `gateway` sits behind the public Application Load Balancer |
| Service discovery | ECS Service Connect (Cloud Map) |
| Events | SNS topics + one SQS queue per consumer, with dead-letter queues |
| Container images | ECR, one repository per service |
| Database | **RDS for PostgreSQL 16** + RDS Proxy (one instance, schema + DB user per service) |
| Cache | ElastiCache (Redis) |
| LLM | Amazon Bedrock (Claude) |
| Raw files / filings | S3 |
| Scheduled ingestion | EventBridge Scheduler → Fargate task |
| Auth | Cognito |
| Secrets | Secrets Manager (DB creds, API keys) |
| Monitoring / cost | CloudWatch, AWS Budgets |
Infrastructure as code with AWS CDK (Python). Separate `dev` and `prod` stacks. CI/CD with GitHub Actions: build, test and deploy only the services that changed; blue/green or rolling deploys per service.

## Build phases (do one at a time, stop and report after each)
1. **Foundation** — monorepo layout, `packages/py-common`, docker-compose (Postgres, Redis, LocalStack), gateway skeleton, OpenTelemetry wiring, CI.
2. **Data services** — market-data, fundamentals, analytics, validation services with their schemas, providers (FMP, SEC EDGAR), ingestion worker and events. Unit + contract tests; every metric and validation rule checked against hand-calculated numbers.
3. **Agent service** — tools calling the services; correct text answers to a test set of prompts; streamed progress events.
   - **R1–R6 — Document intelligence (agentic RAG)** — see [RAG_SPEC.md](RAG_SPEC.md); runs after phase 3.
4. **Design system + frontend** — `packages/ui` tokens and components in Storybook, then Home and Analysis workspace with the signature motion moments; dashboard service and spec rendering.
   - Built as phases **F1–F6** of [FRONTEND_SPEC.md](FRONTEND_SPEC.md).
5. **Filings + narrative + remaining screens** — agent explains *why* numbers moved; Company detail, Compare, Saved analyses, Data quality explorer.
6. **AWS hardening** — CDK stacks (ECS per service, RDS Multi-AZ + Proxy, SNS/SQS, Cognito, Secrets Manager), dashboards and alarms, cost limits, 50-question evaluation set rerun on every change.

## Conventions
- Config via environment variables; `.env.example` committed, `.env` never committed.
- No secrets in code, logs or the dashboard spec.
- Respect provider rate limits; retries with backoff; all ingestion is idempotent (upserts on the unique keys above).
- Type hints everywhere; `ruff` + `mypy` clean; tests must pass before a phase is called done.
