-- agent schema (owner: svc_agent): audit trail of every analysis.
CREATE TABLE analysis_sessions (
  id             UUID PRIMARY KEY,
  user_id        TEXT NOT NULL,
  org_id         TEXT NOT NULL,
  prompt         TEXT NOT NULL,
  scope_category TEXT,
  in_scope       BOOLEAN,
  plan           JSONB,                    -- graph steps taken
  dashboard_spec JSONB,
  narrative      TEXT,
  status         TEXT NOT NULL,            -- running, done, refused, failed
  model          TEXT,
  input_tokens   INTEGER,
  output_tokens  INTEGER,
  unverified     JSONB NOT NULL DEFAULT '[]',
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at    TIMESTAMPTZ
);
CREATE INDEX ix_sessions_user ON analysis_sessions (org_id, user_id, created_at DESC);

CREATE TABLE tool_calls (
  id             BIGSERIAL PRIMARY KEY,
  session_id     UUID NOT NULL REFERENCES analysis_sessions(id) ON DELETE CASCADE,
  tool_name      TEXT NOT NULL,
  input          JSONB NOT NULL,
  ok             BOOLEAN NOT NULL,
  output_summary TEXT,
  duration_ms    INTEGER,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

{{outbox_ddl}}
