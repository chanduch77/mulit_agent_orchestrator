-- fundamentals schema (owner: svc_fundamentals). company_id is market.companies.id (no cross-schema FK).
CREATE TABLE financial_facts (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT NOT NULL,
  metric        TEXT NOT NULL,             -- revenue, net_income, eps_diluted, total_assets, ...
  period_type   TEXT NOT NULL CHECK (period_type IN ('FY','Q')),
  fiscal_year   SMALLINT NOT NULL,
  fiscal_period TEXT NOT NULL,             -- FY, Q1..Q4
  period_start  DATE,
  period_end    DATE NOT NULL,
  value         NUMERIC(24,6) NOT NULL,
  unit          TEXT NOT NULL,             -- USD, USD/shares, shares
  source        TEXT NOT NULL,             -- sec_edgar
  source_ref    TEXT,                      -- accession number
  source_tag    TEXT,                      -- XBRL tag the value came from
  filed_at      DATE,
  is_restated   BOOLEAN NOT NULL DEFAULT FALSE,
  ingested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (company_id, metric, period_type, period_end, source)
);
CREATE INDEX ix_facts_company_metric ON financial_facts (company_id, metric, period_end);

-- What was fetched for each company, and when (drives on-demand refresh + backfill)
CREATE TABLE fetch_status (
  company_id  BIGINT PRIMARY KEY,
  ticker      TEXT NOT NULL,
  cik         INTEGER NOT NULL,
  fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  status      TEXT NOT NULL CHECK (status IN ('ok','no_data','failed')),
  facts       INTEGER NOT NULL DEFAULT 0,
  error       TEXT
);

CREATE TABLE ingestion_runs (
  id           BIGSERIAL PRIMARY KEY,
  job          TEXT NOT NULL,
  started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at  TIMESTAMPTZ,
  status       TEXT NOT NULL CHECK (status IN ('running','ok','partial','failed')),
  rows_written INTEGER NOT NULL DEFAULT 0,
  progress     JSONB NOT NULL DEFAULT '{}',
  error        TEXT
);

{{outbox_ddl}}
