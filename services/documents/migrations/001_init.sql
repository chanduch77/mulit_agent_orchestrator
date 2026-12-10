-- documents schema (owner: svc_documents). pgvector is installed into this schema by the DB admin.
-- Logical model: docs/RAG_SPEC.md. company_id is market.companies.id (no cross-schema FK).
CREATE TABLE documents (
  id            UUID PRIMARY KEY,
  org_id        TEXT NOT NULL,
  owner_id      TEXT NOT NULL,
  filename      TEXT NOT NULL,
  s3_key        TEXT NOT NULL,
  sha256        CHAR(64) NOT NULL,
  mime_type     TEXT NOT NULL,
  size_bytes    BIGINT NOT NULL,
  page_count    INTEGER,
  doc_type      TEXT,                 -- shareholder_letter, annual_report, 10k, 10q, transcript, presentation, other
  company_id    BIGINT,
  ticker        TEXT,
  company_name  TEXT,
  fiscal_year   SMALLINT,
  period_end    DATE,
  status        TEXT NOT NULL CHECK (status IN ('uploaded','parsing','embedding','ready','failed')),
  stage         TEXT,                 -- finer progress for the UI: reading_pages, finding_tables, indexing
  error         TEXT,
  parser        TEXT,                 -- pymupdf (docling / textract on AWS)
  chunk_count   INTEGER NOT NULL DEFAULT 0,
  table_count   INTEGER NOT NULL DEFAULT 0,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (org_id, sha256)
);
CREATE INDEX ix_documents_org ON documents (org_id, created_at DESC);

CREATE TABLE chunks (
  id            UUID PRIMARY KEY,
  document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  org_id        TEXT NOT NULL,         -- tenant filter on EVERY query
  chunk_index   INTEGER NOT NULL,
  chunk_type    TEXT NOT NULL CHECK (chunk_type IN ('text','table','figure_caption')),
  section       TEXT,
  page_start    INTEGER NOT NULL,
  page_end      INTEGER NOT NULL,
  bbox          JSONB,
  company_id    BIGINT,
  fiscal_year   SMALLINT,
  content       TEXT NOT NULL,         -- text, or markdown for tables (what the LLM sees)
  embedded_text TEXT NOT NULL,         -- content with the contextual prefix (what was embedded)
  embedding     vector({{embed_dim}}) NOT NULL,
  content_tsv   TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  metadata      JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_chunks_tsv ON chunks USING gin (content_tsv);
CREATE INDEX ix_chunks_org_doc ON chunks (org_id, document_id);

CREATE TABLE document_tables (
  id            UUID PRIMARY KEY,
  document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_id      UUID REFERENCES chunks(id) ON DELETE SET NULL,
  page          INTEGER NOT NULL,
  title         TEXT,
  columns       JSONB NOT NULL,
  rows          JSONB NOT NULL
);

CREATE TABLE extracted_facts (
  id              UUID PRIMARY KEY,
  document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_id        UUID REFERENCES chunks(id) ON DELETE SET NULL,
  company_id      BIGINT,
  metric          TEXT NOT NULL,
  period_end      DATE,
  fiscal_period   TEXT,
  value           NUMERIC(24,6) NOT NULL,
  unit            TEXT NOT NULL,
  scale           TEXT,
  page            INTEGER NOT NULL,
  quote           TEXT NOT NULL,
  confidence      NUMERIC(4,3) NOT NULL,
  check_status    TEXT NOT NULL DEFAULT 'unchecked'
                  CHECK (check_status IN ('unchecked','matches','differs','no_reference')),
  reference_value NUMERIC(24,6),
  variance_pct    NUMERIC(10,4),
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

{{outbox_ddl}}
