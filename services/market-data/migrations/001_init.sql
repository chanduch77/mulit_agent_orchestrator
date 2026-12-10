-- market schema (owner: svc_market_data). Logical model: docs/PROJECT_SPEC.md.
CREATE TABLE companies (
  id                    BIGSERIAL PRIMARY KEY,
  ticker                TEXT NOT NULL,
  exchange              TEXT NOT NULL,           -- NYSE, NASDAQ (NSE/BSE later)
  name                  TEXT NOT NULL,
  cik                   INTEGER,                 -- SEC id, US only
  country               TEXT,
  sector                TEXT,
  industry              TEXT,
  currency              CHAR(3) NOT NULL DEFAULT 'USD',
  fiscal_year_end_month SMALLINT,
  is_active             BOOLEAN NOT NULL DEFAULT TRUE,
  created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (ticker, exchange)
);
CREATE INDEX ix_companies_ticker ON companies (ticker);
CREATE INDEX ix_companies_cik ON companies (cik);
CREATE INDEX ix_companies_name_lower ON companies (lower(name) text_pattern_ops);

CREATE TABLE peer_groups (
  id          BIGSERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  description TEXT
);
CREATE TABLE peer_group_members (
  group_id   BIGINT REFERENCES peer_groups(id) ON DELETE CASCADE,
  company_id BIGINT REFERENCES companies(id) ON DELETE CASCADE,
  PRIMARY KEY (group_id, company_id)
);

-- Raw closes from the whole-market feed have no adjusted close (adj_close NULL); the service
-- adjusts them from corporate_actions when serving. Tiingo rows carry the provider's adj_close.
CREATE TABLE daily_prices (
  company_id  BIGINT NOT NULL REFERENCES companies(id),
  trade_date  DATE   NOT NULL,
  open        NUMERIC(20,6),
  high        NUMERIC(20,6),
  low         NUMERIC(20,6),
  close       NUMERIC(20,6) NOT NULL,
  adj_close   NUMERIC(20,6),
  volume      BIGINT,
  source      TEXT NOT NULL,
  ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, trade_date, source)
) PARTITION BY RANGE (trade_date);

DO $$
BEGIN
  FOR y IN 1990..2030 LOOP
    EXECUTE format('CREATE TABLE daily_prices_%s PARTITION OF daily_prices
                    FOR VALUES FROM (%L) TO (%L)', y, make_date(y, 1, 1), make_date(y + 1, 1, 1));
  END LOOP;
END $$;

CREATE TABLE corporate_actions (
  id          BIGSERIAL PRIMARY KEY,
  company_id  BIGINT NOT NULL REFERENCES companies(id),
  action_date DATE NOT NULL,                 -- ex-dividend date / split execution date
  action_type TEXT NOT NULL CHECK (action_type IN ('dividend','split')),
  value       NUMERIC(20,6) NOT NULL,        -- cash per share, or split ratio (new/old, 10 for 10:1)
  source      TEXT NOT NULL,
  UNIQUE (company_id, action_date, action_type, source)
);

CREATE TABLE ingestion_runs (
  id           BIGSERIAL PRIMARY KEY,
  job          TEXT NOT NULL,                -- universe, daily_prices, corporate_actions, history
  source       TEXT NOT NULL,
  params       JSONB NOT NULL DEFAULT '{}',
  started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at  TIMESTAMPTZ,
  status       TEXT NOT NULL CHECK (status IN ('running','ok','partial','failed')),
  rows_written INTEGER NOT NULL DEFAULT 0,
  progress     JSONB NOT NULL DEFAULT '{}',
  error        TEXT
);

-- Which whole-market days are loaded (weekends/holidays are recorded with 0 rows)
CREATE TABLE market_days_loaded (
  source     TEXT NOT NULL,
  trade_date DATE NOT NULL,
  rows       INTEGER NOT NULL,
  loaded_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (source, trade_date)
);

-- Free-plan guard: Tiingo allows a limited number of distinct symbols per month
CREATE TABLE provider_symbol_usage (
  provider TEXT NOT NULL,
  month    CHAR(7) NOT NULL,                 -- YYYY-MM
  symbol   TEXT NOT NULL,
  PRIMARY KEY (provider, month, symbol)
);

{{outbox_ddl}}
