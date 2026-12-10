-- analytics schema (owner: svc_analytics). company_id is market.companies.id (no cross-schema FK).
CREATE TABLE metrics (
  id             BIGSERIAL PRIMARY KEY,
  company_id     BIGINT NOT NULL,
  ticker         TEXT NOT NULL,
  metric         TEXT NOT NULL,            -- tsr_cagr, price_cagr, revenue_cagr, eps_diluted_cagr, net_margin, ...
  window_years   SMALLINT NOT NULL,        -- 1, 3, 5, 10 (0 = point in time)
  as_of_date     DATE NOT NULL,
  value          NUMERIC(20,8),            -- NULL if not computable
  inputs         JSONB NOT NULL,           -- start/end values + dates + filings used
  issues         JSONB NOT NULL DEFAULT '[]',
  quality_status TEXT NOT NULL CHECK (quality_status IN ('ok','warning','fail')),
  computed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (company_id, metric, window_years, as_of_date)
);
CREATE INDEX ix_metrics_lookup ON metrics (ticker, metric, window_years, as_of_date DESC);

-- Companies whose inputs changed (filled by the event consumer, drained by a background loop)
CREATE TABLE recompute_queue (
  company_id  BIGINT PRIMARY KEY,
  ticker      TEXT,
  reason      TEXT NOT NULL,
  queued_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

{{outbox_ddl}}
