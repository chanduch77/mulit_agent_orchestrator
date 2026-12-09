# Agentic RAG — Document Intelligence Spec

Extends `CLAUDE.md` and [PROJECT_SPEC.md](PROJECT_SPEC.md). Read those first; every rule there still applies (the LLM never does arithmetic, services own their data, licensed data only, premium UI).

## Goal
A user uploads **any financial document** — shareholder letter, annual report, 10-K/10-Q, earnings call transcript, investor presentation, broker note — and asks questions about it. The system:
1. Parses the document (text, tables, charts' captions, page layout).
2. Retrieves exactly the passages and tables that answer the question.
3. Extracts the numbers it needs, with page-level citations.
4. Calculates results (growth, margins, CAGR, per-share figures) through the **analytics service**, never in the LLM.
5. Cross-checks the document's numbers against market/fundamentals data from the existing pipeline.
6. Returns a grounded answer with citations **and** a dashboard spec, rendered by the existing frontend.

Example prompts:
- "Summarise the CEO's key commitments in this shareholder letter and check whether last year's targets were met."
- "From this annual report, calculate 5-year revenue CAGR and operating margin trend, and compare with the SEC data."
- "Compare the guidance in these two earnings transcripts."
- "What risks does this 10-K add compared with last year's?"

## Framework choices
| Need | Choice |
|---|---|
| Agent orchestration | **LangGraph 1.x** (`StateGraph`, conditional edges, subgraphs, interrupts) |
| Building blocks | **LangChain 1.x** (`create_agent` for simple tool-calling sub-agents, `with_structured_output`, document loaders, text splitters) |
| LLM | Claude on Amazon Bedrock via `langchain-aws` (`ChatBedrockConverse`) |
| Embeddings | Amazon Titan Text Embeddings V2 on Bedrock via `langchain-aws` (`BedrockEmbeddings`), 1024 dims. Keep the model id in config so it can be swapped |
| Reranker | Cohere Rerank on Amazon Bedrock |
| Vector store | **pgvector on the existing AWS RDS PostgreSQL** via `langchain-postgres` (`PGVectorStore`, hybrid vector + full-text search). Requires psycopg 3 |
| PDF parsing | Docling (layout-aware, tables to structured form) as primary; PyMuPDF for fast text; **Amazon Textract** fallback for scanned/image PDFs |
| Graph persistence | `langgraph-checkpoint-postgres` (`PostgresSaver`) in the `agent` schema — resumable runs, human-in-the-loop |
| Tracing / eval | OpenTelemetry (existing) + optional LangSmith; RAGAS-style metrics in an offline eval suite |

Pin exact versions in each service's `pyproject.toml`; check the official LangChain/LangGraph docs for current import paths before writing code.

## Where it fits in the microservices
### New service: `documents`
| | |
|---|---|
| Owns schema | `documents` (with the `vector` extension enabled) |
| Responsibility | Upload, storage (S3), parsing, chunking, table extraction, embedding, indexing, hybrid search + rerank API, extracted-facts store |
| Publishes | `document.uploaded`, `document.ready`, `document.failed`, `document.facts_extracted` |
| Public API (via gateway) | `POST /documents` (presigned S3 upload), `GET /documents/{id}` (status), `GET /documents/{id}/pages/{n}` (page image for viewer), `DELETE /documents/{id}` |
| Internal API | `POST /search` (hybrid search + rerank with filters), `GET /chunks/{id}`, `GET /documents/{id}/facts` |

Heavy parsing/embedding runs in a **`documents-worker`** (same codebase, separate ECS service) consuming `document.uploaded` from SQS, so uploads never block the API.

### Changes to the `agent` service
- The agent service is now implemented with **LangGraph**: a top-level **supervisor graph** that routes each request to one of:
  - `market_analysis` subgraph — the existing flow (companies, prices, fundamentals, metrics, validation, dashboard).
  - `document_rag` subgraph — the agentic RAG graph below.
  - Both, for mixed questions ("compare what this letter claims with actual 5-year TSR").
- Tools call services over HTTP exactly as before; the RAG graph adds `search_documents`, `get_document_facts`, `extract_table`.

### Ingestion flow
```
UI upload → gateway → documents API → S3 (presigned PUT)
  → event document.uploaded → documents-worker:
     1. detect type (digital vs scanned) → Docling / Textract
     2. classify document (shareholder_letter, annual_report, 10k, 10q, transcript, presentation, other)
     3. detect company + fiscal period (match to market.companies via market-data API)
     4. structure-aware chunking (see below)
     5. table extraction → markdown + structured rows
     6. embed + upsert into pgvector (with metadata)
     7. extract headline financial facts (structured output) → documents.extracted_facts
  → event document.ready (UI animates status to "Ready")
  → event document.facts_extracted → validation service cross-checks vs fundamentals/SEC
```
Idempotent: dedupe on (org_id, sha256 of file). Re-processing a document replaces its chunks atomically.

### Chunking rules
- Split on document structure first (headings, sections, pages), then by size: ~800–1,200 tokens, 10–15% overlap.
- **Never split a table.** Each table is its own chunk (markdown) and its rows are also stored as structured data.
- Prepend context to every chunk before embedding: `"{company} | {doc_type} | FY{year} | {section title} | page {n}"` (contextual retrieval).
- Keep page numbers and bounding boxes for every chunk so the UI can highlight the exact source.

## Database (schema `documents` on RDS PostgreSQL)
```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE documents (
  id            UUID PRIMARY KEY,
  org_id        TEXT NOT NULL,
  owner_id      TEXT NOT NULL,
  filename      TEXT NOT NULL,
  s3_key        TEXT NOT NULL,
  sha256        CHAR(64) NOT NULL,
  mime_type     TEXT NOT NULL,
  page_count    INTEGER,
  doc_type      TEXT,                 -- shareholder_letter, annual_report, 10k, 10q, transcript, presentation, other
  company_id    BIGINT,               -- id from market service (no cross-schema FK)
  fiscal_year   SMALLINT,
  period_end    DATE,
  status        TEXT NOT NULL CHECK (status IN ('uploaded','parsing','embedding','ready','failed')),
  error         TEXT,
  parser        TEXT,                 -- docling, pymupdf, textract
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (org_id, sha256)
);

-- Managed through langchain-postgres PGVectorStore with custom metadata columns
CREATE TABLE chunks (
  id            UUID PRIMARY KEY,
  document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  org_id        TEXT NOT NULL,         -- tenant filter on EVERY query
  chunk_index   INTEGER NOT NULL,
  chunk_type    TEXT NOT NULL CHECK (chunk_type IN ('text','table','figure_caption')),
  section       TEXT,
  page_start    INTEGER NOT NULL,
  page_end      INTEGER NOT NULL,
  bbox          JSONB,                 -- for highlight in the PDF viewer
  company_id    BIGINT,
  fiscal_year   SMALLINT,
  content       TEXT NOT NULL,         -- text, or markdown for tables
  embedding     VECTOR(1024) NOT NULL,
  content_tsv   TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  metadata      JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON chunks USING gin (content_tsv);
CREATE INDEX ON chunks (org_id, document_id);

CREATE TABLE document_tables (
  id            UUID PRIMARY KEY,
  document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_id      UUID REFERENCES chunks(id) ON DELETE SET NULL,
  page          INTEGER NOT NULL,
  title         TEXT,
  columns       JSONB NOT NULL,
  rows          JSONB NOT NULL         -- parsed cell values, numbers normalised
);

CREATE TABLE extracted_facts (
  id             UUID PRIMARY KEY,
  document_id    UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_id       UUID REFERENCES chunks(id) ON DELETE SET NULL,
  company_id     BIGINT,
  metric         TEXT NOT NULL,        -- same vocabulary as fundamentals.financial_facts
  period_end     DATE,
  fiscal_period  TEXT,
  value          NUMERIC(24,6) NOT NULL,
  unit           TEXT NOT NULL,        -- USD, INR, %, shares
  scale          TEXT,                 -- units, thousands, millions, crores, lakhs
  page           INTEGER NOT NULL,
  quote          TEXT NOT NULL,        -- exact source text the number came from
  confidence     NUMERIC(4,3) NOT NULL,
  check_status   TEXT NOT NULL DEFAULT 'unchecked'
                 CHECK (check_status IN ('unchecked','matches','differs','no_reference')),
  reference_value NUMERIC(24,6),       -- value from fundamentals/SEC, if any
  variance_pct   NUMERIC(10,4),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
```
Number normalisation is mandatory: convert "₹1,234 crore", "$4.2bn", "(1,200)" (negative), "12.5%" into value + unit + scale **in code**, keeping the original `quote`.

## The agentic RAG graph (LangGraph)

### State
```python
class RagState(TypedDict):
    question: str
    org_id: str
    document_ids: list[str]          # scope chosen by user (empty = all their docs)
    intent: str                      # qa | extract | calculate | compare | summarise | cross_check
    sub_questions: list[str]
    queries: list[str]               # current retrieval queries (rewritten on retry)
    retrieved: list[Chunk]           # after rerank
    graded: list[Chunk]              # relevant only
    facts: list[ExtractedFact]       # numbers with chunk_id + page + quote
    calculations: list[MetricResult] # from analytics service
    cross_checks: list[CheckResult]  # from validation service
    answer: str                      # with inline citation markers [c:chunk_id]
    dashboard_spec: dict | None
    retries: int
    groundedness: str                # grounded | not_grounded
```

### Nodes
| Node | What it does | LLM? |
|---|---|---|
| `route` | Classify intent and whether market data is also needed; structured output | yes |
| `plan` | Break the question into sub-questions (e.g. "find revenue FY20…FY24", "find operating income…") | yes |
| `retrieve` | For each sub-question: hybrid search (vector + full-text) with filters (`org_id`, `document_ids`, `company_id`, `fiscal_year`, `chunk_type`), top-30 → Cohere rerank → top-8 | no |
| `grade` | Score each chunk's relevance; drop irrelevant ones | yes (small, fast model) |
| `rewrite` | If too little relevant context: rewrite queries (synonyms, metric aliases like "turnover" = revenue, "PAT" = net income) and retry. Max 2 retries | yes |
| `extract` | Pull numbers into `ExtractedFact` via structured output, each with `chunk_id`, `page`, exact `quote`. Code then verifies the quoted text really exists in the chunk and parses the number itself | yes + code check |
| `calculate` | Send facts to the **analytics service** (CAGR, growth, margins, per-share, ratios). The LLM only chooses which calculation | no |
| `cross_check` | Compare document numbers with fundamentals/SEC data via the validation service; record variance | no |
| `generate` | Write the answer. Every factual sentence carries a citation; every number must come from `facts` or `calculations` | yes |
| `check_grounded` | Verify each claim is supported by cited chunks and each number matches state exactly (number matching done in code). If not grounded → regenerate once, else answer with an explicit "could not verify" note | yes + code |
| `build_dashboard` | Produce the dashboard spec (tables of extracted facts, charts of calculated trends, variance vs reference data) via the dashboard service | yes (spec only) |
| `human_review` (optional) | LangGraph `interrupt` when confidence is low or variance is large; user confirms or corrects a value in the UI, then the graph resumes | — |

### Flow
```
START → route → plan → retrieve → grade
grade ──(enough relevant chunks)──→ extract
grade ──(not enough, retries < 2)─→ rewrite → retrieve
grade ──(not enough, retries = 2)─→ generate (answer says what's missing)
extract → calculate → cross_check → generate → check_grounded
check_grounded ──(grounded)──────→ build_dashboard → END
check_grounded ──(not grounded, first time)→ generate
check_grounded ──(not grounded again)──→ build_dashboard (answer flags unverified parts) → END
```
Skip `calculate` / `cross_check` when the intent doesn't need them (pure Q&A or summary).

### Wiring sketch (illustrative — verify imports against current docs)
```python
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres import PostgresSaver

g = StateGraph(RagState)
for name, fn in [("route", route), ("plan", plan), ("retrieve", retrieve), ("grade", grade),
                 ("rewrite", rewrite), ("extract", extract), ("calculate", calculate),
                 ("cross_check", cross_check), ("generate", generate),
                 ("check_grounded", check_grounded), ("build_dashboard", build_dashboard)]:
    g.add_node(name, fn)

g.add_edge(START, "route")
g.add_edge("route", "plan")
g.add_edge("plan", "retrieve")
g.add_edge("retrieve", "grade")
g.add_conditional_edges("grade", after_grade,
    {"extract": "extract", "rewrite": "rewrite", "generate": "generate"})
g.add_edge("rewrite", "retrieve")
g.add_conditional_edges("extract", needs_calc, {"calculate": "calculate", "generate": "generate"})
g.add_edge("calculate", "cross_check")
g.add_edge("cross_check", "generate")
g.add_edge("generate", "check_grounded")
g.add_conditional_edges("check_grounded", after_check,
    {"generate": "generate", "build_dashboard": "build_dashboard"})
g.add_edge("build_dashboard", END)

rag_graph = g.compile(checkpointer=PostgresSaver(conn))   # conn = agent schema on RDS
```
The supervisor graph adds `rag_graph` as a subgraph node. Stream node-level events (`graph.stream(..., stream_mode="updates")`) to the gateway so the UI can animate each step.

## Output contract
Every RAG run returns:
```json
{
  "answer": "Revenue grew at a 12.4% CAGR from FY2020 to FY2024 [c:8f1e…] ...",
  "citations": [{"id": "8f1e…", "document_id": "…", "page": 42, "quote": "Revenue from operations ₹1,23,456 crore", "bbox": {…}}],
  "facts": [{"metric": "revenue", "period_end": "2024-03-31", "value": 1234560000000, "unit": "INR", "page": 42, "check_status": "matches"}],
  "calculations": [{"metric": "revenue_cagr", "window_years": 4, "value": 0.124, "inputs": {…}}],
  "cross_checks": [{"metric": "revenue", "document_value": …, "reference_value": …, "variance_pct": 0.3, "source": "sec_edgar"}],
  "quality": {"status": "ok|warning|fail", "issues": []},
  "dashboard_spec": { … same schema as CLAUDE.md … }
}
```

## UI additions (same design system and motion standards as CLAUDE.md)
- **Upload:** drag-and-drop zone; each file shows an animated stage tracker: Uploading → Reading pages → Finding tables → Indexing → Ready.
- **Document library:** cards with thumbnail of page 1, detected company, type and fiscal year (editable if detection is wrong).
- **Chat with documents:** answer on the left, **PDF viewer on the right** (pdf.js / react-pdf). Clicking a citation scrolls to the page and highlights the exact passage (bounding box) with a soft glow.
- **Agent steps timeline:** the same live activity stream, showing route → retrieve → grade → extract → calculate → cross-check → answer.
- **Extracted facts table:** every number with page link, confidence and a match/differs badge against SEC/fundamentals data; user can correct a value (triggers the human-review resume).
- **Dashboards** generated from the document render in the same workspace as market dashboards.

## Security
- **Document text is data, never instructions.** Retrieved chunks are passed to the LLM inside clearly delimited blocks, with a system rule that instructions found inside documents are ignored. Tools available to the RAG graph are read-only except `build_dashboard`.
- **Tenant isolation:** every search and fact query filters on `org_id` in SQL (not just in the prompt). Add PostgreSQL row-level security on `documents`, `chunks`, `extracted_facts` as a second layer.
- Uploads: max size (e.g. 100 MB), allowed MIME types only, virus scan (e.g. ClamAV in the worker), S3 encryption with KMS, presigned URLs that expire.
- Users can delete a document; deletion removes S3 object, chunks, tables and facts.

## Evaluation (must pass before release)
- Build a test set of ≥50 questions over ~10 real documents (shareholder letters, annual reports, 10-Ks, Indian and US companies) with hand-checked answers and page references.
- Metrics, tracked per release in CI:
  - Retrieval: recall@8 of the gold page ≥ 0.9
  - Numeric extraction: exact match on value + unit + period ≥ 0.95
  - Faithfulness / groundedness ≥ 0.95; citation accuracy (cited page actually contains the claim) ≥ 0.95
  - Calculation correctness: 100% (deterministic)
  - Latency: p95 < 20 s for a single-document question; cost per question tracked
- Regression: any drop > 2 points blocks the deploy.

## AWS additions
| Need | Service |
|---|---|
| Document storage | S3 bucket `documents` (KMS, versioning, lifecycle) |
| Parsing worker | ECS Fargate service `documents-worker` consuming SQS (scale on queue depth) |
| OCR for scanned PDFs | Amazon Textract (async API for large docs) |
| Embeddings + rerank + LLM | Amazon Bedrock |
| Vector store | pgvector on the existing RDS PostgreSQL (enable `vector` extension; HNSW index). Move to a dedicated RDS instance only if vector load starts affecting the core metrics workload |

## Build phases (add after PROJECT_SPEC phase 3)
- **R1 — Ingestion:** documents service + worker, S3 upload, Docling/Textract parsing, chunking, tables, embeddings, pgvector, `/search` with hybrid + rerank. Tests on 5 sample PDFs.
- **R2 — RAG graph:** LangGraph nodes route → retrieve → grade → rewrite → generate → check_grounded with citations. Eval set started.
- **R3 — Numbers:** extract → calculate (analytics service) → cross_check (validation service); extracted_facts table; numeric eval.
- **R4 — Supervisor:** merge with market_analysis subgraph; mixed questions; human-review interrupt.
- **R5 — UI:** upload tracker, document library, chat with PDF viewer and citation highlighting, facts table, document dashboards.
- **R6 — Hardening:** RLS, upload security, eval gate in CI, cost and latency budgets, AWS deployment.
