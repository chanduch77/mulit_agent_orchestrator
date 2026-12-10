"""Settings, storage, the ingestion pipeline and hybrid search - shared by the API and the worker."""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import httpx
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from documents.detect import detect
from documents.embed import Embedder, FastEmbedEmbedder, FastEmbedReranker, Reranker, vector_literal
from documents.parsing import chunk_elements, context_prefix, parse_pdf
from py_common.runtime import ServiceRuntime
from py_common.settings import ServiceSettings

log = logging.getLogger("documents")


class DocumentsSettings(ServiceSettings):
    service_name: str = "documents"
    db_schema: str | None = "documents"
    s3_bucket: str = "documents"
    max_upload_mb: int = Field(default=100, ge=1, le=500)
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_dim: int = 384
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    model_cache_dir: str | None = None
    market_data_url: str = "http://market-data:8001"
    events_queue: str | None = None            # documents-events (document.uploaded)
    process_inline: bool = False               # no worker running: process in the API process


class Storage:
    def __init__(self, settings: DocumentsSettings) -> None:
        import boto3

        self.bucket = settings.s3_bucket
        self.s3 = boto3.client("s3", region_name=settings.aws_region, endpoint_url=settings.aws_endpoint_url)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type,
                           ServerSideEncryption="AES256")

    def get(self, key: str) -> bytes:
        body: bytes = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return body

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)


@dataclass
class Models:
    settings: DocumentsSettings

    @cached_property
    def embedder(self) -> Embedder:
        return FastEmbedEmbedder(self.settings.embed_model, self.settings.embed_dim, self.settings.model_cache_dir)

    @cached_property
    def reranker(self) -> Reranker:
        return FastEmbedReranker(self.settings.rerank_model, self.settings.model_cache_dir)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def set_status(rt: ServiceRuntime, doc_id: uuid.UUID, status: str, stage: str | None = None, **fields: Any) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    with rt.factory() as s, s.begin():
        s.execute(text(f"UPDATE documents SET status = :status, stage = :stage, updated_at = now()"  # noqa: S608
                       f"{', ' + sets if sets else ''} WHERE id = :id"),
                  {"id": doc_id, "status": status, "stage": stage, **fields})


def resolve_company(market_url: str, candidates: list[str]) -> dict[str, Any] | None:
    """First candidate ticker market-data knows about."""
    for t in candidates:
        try:
            r = httpx.get(f"{market_url}/v1/companies/{t}", timeout=5)
        except httpx.HTTPError:
            return None
        if r.status_code == 200:
            company: dict[str, Any] = r.json()
            return company
    return None


def process_document(rt: ServiceRuntime, settings: DocumentsSettings, storage: Storage, models: Models,
                     doc_id: uuid.UUID) -> None:
    """Parse -> detect -> chunk -> embed -> store, replacing any earlier chunks atomically."""
    with rt.factory() as s:
        doc = s.execute(text("SELECT * FROM documents WHERE id = :i"), {"i": doc_id}).mappings().first()
    if doc is None:
        log.warning("document vanished before processing", extra={"document_id": str(doc_id)})
        return
    try:
        set_status(rt, doc_id, "parsing", "reading_pages")
        data = storage.get(doc["s3_key"])
        parsed = parse_pdf(data)
        if parsed.scanned:
            raise ValueError("this PDF looks scanned (no text layer). OCR runs with Amazon Textract on AWS; "
                             "locally please upload a text-based PDF")
        set_status(rt, doc_id, "parsing", "finding_tables", page_count=parsed.page_count, parser="pymupdf")
        det = detect(parsed.first_pages_text)
        company = resolve_company(settings.market_data_url, det.ticker_candidates)
        chunks = chunk_elements(parsed.elements)
        if not chunks:
            raise ValueError("no text found in this PDF")
        set_status(rt, doc_id, "embedding", "indexing", doc_type=det.doc_type, fiscal_year=det.fiscal_year,
                   company_id=company["id"] if company else None, ticker=company["ticker"] if company else None,
                   company_name=company["name"] if company else None)
        cname = company["name"] if company else None
        embedded = [f"{context_prefix(cname, det.doc_type, det.fiscal_year, c.section, c.page_start)}\n{c.content}"
                    for c in chunks]
        vectors = models.embedder.embed(embedded)
        with rt.factory() as s, s.begin():
            s.execute(text("DELETE FROM chunks WHERE document_id = :d"), {"d": doc_id})
            s.execute(text("DELETE FROM document_tables WHERE document_id = :d"), {"d": doc_id})
            tables = 0
            for c, emb_text, vec in zip(chunks, embedded, vectors, strict=True):
                cid = uuid.uuid4()
                s.execute(text("""
                    INSERT INTO chunks (id, document_id, org_id, chunk_index, chunk_type, section, page_start, page_end,
                                        bbox, company_id, fiscal_year, content, embedded_text, embedding, metadata)
                    VALUES (:id, :d, :org, :idx, :t, :sec, :ps, :pe, CAST(:bbox AS jsonb), :cid, :fy, :content,
                            :emb_text, CAST(:vec AS vector), CAST(:meta AS jsonb))"""),
                    {"id": cid, "d": doc_id, "org": doc["org_id"], "idx": c.index, "t": c.chunk_type, "sec": c.section,
                     "ps": c.page_start, "pe": c.page_end, "bbox": json.dumps(c.bboxes),
                     "cid": company["id"] if company else None, "fy": det.fiscal_year, "content": c.content,
                     "emb_text": emb_text, "vec": vector_literal(vec),
                     "meta": json.dumps({"doc_type": det.doc_type, "filename": doc["filename"]})})
                if c.chunk_type == "table" and c.table_rows:
                    tables += 1
                    s.execute(text("""INSERT INTO document_tables (id, document_id, chunk_id, page, title, columns, rows)
                                      VALUES (:id, :d, :c, :p, :t, CAST(:cols AS jsonb), CAST(:rows AS jsonb))"""),
                              {"id": uuid.uuid4(), "d": doc_id, "c": cid, "p": c.page_start, "t": c.section,
                               "cols": json.dumps(c.table_rows[0]), "rows": json.dumps(c.table_rows[1:])})
            s.execute(text("""UPDATE documents SET status = 'ready', stage = 'ready', chunk_count = :n,
                              table_count = :t, error = NULL, updated_at = now() WHERE id = :d"""),
                      {"n": len(chunks), "t": tables, "d": doc_id})
            rt.emit(s, "document.ready", {"document_id": str(doc_id), "org_id": doc["org_id"], "chunks": len(chunks),
                                          "tables": tables, "company_id": company["id"] if company else None})
        log.info("document ready", extra={"document_id": str(doc_id), "chunks": len(chunks), "pages": parsed.page_count})
    except Exception as e:
        log.exception("document processing failed", extra={"document_id": str(doc_id)})
        set_status(rt, doc_id, "failed", "failed", error=str(e)[:500])
        with rt.factory() as s, s.begin():
            rt.emit(s, "document.failed", {"document_id": str(doc_id), "org_id": doc["org_id"], "error": str(e)[:500]})


# ------------------------------------------------------------------ hybrid search
def hybrid_search(s: Session, models: Models, *, org_id: str, query: str, document_ids: list[str] | None,
                  chunk_type: str | None, k: int = 8, candidates: int = 30, rerank: bool = True) -> list[dict[str, Any]]:
    """Vector (cosine) + full-text candidates, fused with reciprocal rank fusion, then cross-encoder
    rerank. org_id is filtered in SQL on every query (tenant isolation)."""
    qvec = vector_literal(models.embedder.embed_query(query))
    params = {"org": org_id, "docs": document_ids or None, "ct": chunk_type, "n": candidates, "q": query, "v": qvec}
    where = """c.org_id = :org AND d.status = 'ready'
               AND (CAST(:docs AS uuid[]) IS NULL OR c.document_id = ANY(CAST(:docs AS uuid[])))
               AND (CAST(:ct AS text) IS NULL OR c.chunk_type = :ct)"""
    cols = """c.id, c.document_id, c.chunk_type, c.section, c.page_start, c.page_end, c.bbox, c.content,
              d.filename, d.ticker, d.doc_type, d.fiscal_year"""
    vec_rows = s.execute(text(f"""SELECT {cols} FROM chunks c JOIN documents d ON d.id = c.document_id
                                  WHERE {where} ORDER BY c.embedding <=> CAST(:v AS vector) LIMIT :n"""),  # noqa: S608
                         params).mappings().all()
    fts_rows = s.execute(text(f"""SELECT {cols} FROM chunks c JOIN documents d ON d.id = c.document_id
                                  WHERE {where} AND c.content_tsv @@ websearch_to_tsquery('english', :q)
                                  ORDER BY ts_rank_cd(c.content_tsv, websearch_to_tsquery('english', :q)) DESC
                                  LIMIT :n"""), params).mappings().all()  # noqa: S608
    fused: dict[Any, dict[str, Any]] = {}
    for rank_list, label in ((vec_rows, "vector"), (fts_rows, "keyword")):
        for rank, r in enumerate(rank_list):
            item = fused.setdefault(r["id"], {**dict(r), "rrf": 0.0, "matched_by": []})
            item["rrf"] += 1.0 / (60 + rank)
            item["matched_by"].append(label)
    items = sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)[:candidates]
    if rerank and items:
        scores = models.reranker.scores(query, [i["content"][:2000] for i in items])
        for i, sc in zip(items, scores, strict=True):
            i["rerank_score"] = sc
        items.sort(key=lambda x: x["rerank_score"], reverse=True)
    out = []
    for i in items[:k]:
        out.append({"chunk_id": str(i["id"]), "document_id": str(i["document_id"]), "filename": i["filename"],
                    "ticker": i["ticker"], "doc_type": i["doc_type"], "fiscal_year": i["fiscal_year"],
                    "chunk_type": i["chunk_type"], "section": i["section"], "page_start": i["page_start"],
                    "page_end": i["page_end"], "bbox": i["bbox"], "content": i["content"],
                    "matched_by": i["matched_by"], "score": round(float(i.get("rerank_score", i["rrf"])), 4)})
    return out
