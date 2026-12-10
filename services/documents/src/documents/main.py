"""documents service API: upload, status, page images, tables, delete, hybrid search.
Owns schema `documents` (pgvector). Heavy parsing/embedding runs in the documents-worker."""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from documents.core import DocumentsSettings, Models, Storage, hybrid_search, process_document, sha256
from documents.parsing import render_page_png
from py_common.correlation import CorrelationIdMiddleware
from py_common.health import health_router
from py_common.logging import configure_logging
from py_common.runtime import ServiceRuntime
from py_common.telemetry import setup_telemetry

log = logging.getLogger("documents")
_PKG = Path(__file__).resolve().parent
MIGRATIONS = _PKG / "_migrations" if (_PKG / "_migrations").is_dir() else _PKG.parents[1] / "migrations"
PDF_MAGIC = b"%PDF-"
DOC_COLS = """id, org_id, owner_id, filename, sha256, mime_type, size_bytes, page_count, doc_type, company_id, ticker,
              company_name, fiscal_year, status, stage, error, parser, chunk_count, table_count, created_at, updated_at"""

OrgId = Annotated[str, Header(alias="X-Org-Id", min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:@-]+$")]
UserId = Annotated[str, Header(alias="X-User-Id", min_length=1, max_length=200)]


class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    document_ids: list[uuid.UUID] | None = None
    chunk_type: str | None = Field(default=None, pattern="^(text|table|figure_caption)$")
    k: int = Field(default=8, ge=1, le=30)
    rerank: bool = True


def runtime(settings: DocumentsSettings) -> ServiceRuntime:
    return ServiceRuntime(settings, MIGRATIONS, {"embed_dim": settings.embed_dim})


def create_app(settings: DocumentsSettings | None = None) -> FastAPI:
    settings = settings or DocumentsSettings()
    configure_logging(settings.service_name, settings.log_level)
    rt = runtime(settings)
    storage = Storage(settings)
    models = Models(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt.start()
        # load the models once at start-up so the first search is fast
        await asyncio.to_thread(lambda: (models.embedder, models.reranker))
        yield
        await rt.stop()

    app = FastAPI(title="documents", version="1.0.0", lifespan=lifespan)
    app.state.rt = rt
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"postgres": rt.db_ready}))

    def doc_or_404(org: str, doc_id: uuid.UUID) -> dict[str, Any]:
        with rt.factory() as s:
            row = s.execute(text(f"SELECT {DOC_COLS}, s3_key FROM documents WHERE id = :i AND org_id = :o"),  # noqa: S608
                            {"i": doc_id, "o": org}).mappings().first()
        if row is None:
            raise HTTPException(404, "document not found")
        return dict(row)

    @app.post("/v1/documents", status_code=201, tags=["documents"])
    async def upload(org: OrgId, user: UserId, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        """Upload a PDF (max size from settings). Duplicate files (same bytes) return the existing document."""
        limit = settings.max_upload_mb * 1024 * 1024
        data = await file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"file is larger than {settings.max_upload_mb} MB")
        if not data.startswith(PDF_MAGIC):
            raise HTTPException(415, "only PDF files are accepted")
        digest = sha256(data)
        filename = Path(file.filename or "document.pdf").name[:200]
        with rt.factory() as s:
            existing = s.execute(text("SELECT id FROM documents WHERE org_id = :o AND sha256 = :h"),
                                 {"o": org, "h": digest}).scalar_one_or_none()
        if existing is not None:
            return {**doc_or_404(org, existing), "duplicate": True}
        doc_id = uuid.uuid4()
        key = f"{org}/{doc_id}.pdf"
        await asyncio.to_thread(storage.put, key, data, "application/pdf")
        with rt.factory() as s, s.begin():
            s.execute(text("""INSERT INTO documents (id, org_id, owner_id, filename, s3_key, sha256, mime_type, size_bytes,
                                                     status, stage)
                              VALUES (:id, :o, :u, :f, :k, :h, 'application/pdf', :n, 'uploaded', 'uploaded')"""),
                      {"id": doc_id, "o": org, "u": user, "f": filename, "k": key, "h": digest, "n": len(data)})
            rt.emit(s, "document.uploaded", {"document_id": str(doc_id), "org_id": org, "s3_key": key})
        if settings.process_inline:
            asyncio.create_task(asyncio.to_thread(process_document, rt, settings, storage, models, doc_id))  # noqa: RUF006
        return {**doc_or_404(org, doc_id), "duplicate": False}

    @app.get("/v1/documents", tags=["documents"])
    def list_documents(org: OrgId, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[dict[str, Any]]:
        with rt.factory() as s:
            return [dict(r) for r in s.execute(text(
                f"SELECT {DOC_COLS} FROM documents WHERE org_id = :o ORDER BY created_at DESC LIMIT :l"),  # noqa: S608
                {"o": org, "l": limit}).mappings()]

    @app.get("/v1/documents/{doc_id}", tags=["documents"])
    def get_document(org: OrgId, doc_id: uuid.UUID) -> dict[str, Any]:
        d = doc_or_404(org, doc_id)
        d.pop("s3_key", None)
        return d

    @app.get("/v1/documents/{doc_id}/pages/{page}", tags=["documents"],
             responses={200: {"content": {"image/png": {}}}})
    async def page_image(org: OrgId, doc_id: uuid.UUID, page: int) -> Response:
        d = doc_or_404(org, doc_id)
        data = await asyncio.to_thread(storage.get, d["s3_key"])
        try:
            png = await asyncio.to_thread(render_page_png, data, page)
        except IndexError as e:
            raise HTTPException(404, "no such page") from e
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/v1/documents/{doc_id}/tables", tags=["documents"])
    def tables(org: OrgId, doc_id: uuid.UUID) -> list[dict[str, Any]]:
        doc_or_404(org, doc_id)
        with rt.factory() as s:
            return [dict(r) for r in s.execute(text("""SELECT id, chunk_id, page, title, columns, rows
                FROM document_tables WHERE document_id = :d ORDER BY page"""), {"d": doc_id}).mappings()]

    @app.delete("/v1/documents/{doc_id}", status_code=204, tags=["documents"])
    async def delete(org: OrgId, doc_id: uuid.UUID) -> Response:
        """Removes the stored file, chunks, tables and facts."""
        d = doc_or_404(org, doc_id)
        await asyncio.to_thread(storage.delete, d["s3_key"])
        with rt.factory() as s, s.begin():
            s.execute(text("DELETE FROM documents WHERE id = :i AND org_id = :o"), {"i": doc_id, "o": org})
        return Response(status_code=204)

    @app.post("/v1/documents/{doc_id}:reprocess", status_code=202, tags=["documents"])
    async def reprocess(org: OrgId, doc_id: uuid.UUID) -> dict[str, Any]:
        doc_or_404(org, doc_id)
        with rt.factory() as s, s.begin():
            s.execute(text("UPDATE documents SET status='uploaded', stage='uploaded', error=NULL WHERE id=:i"), {"i": doc_id})
            rt.emit(s, "document.uploaded", {"document_id": str(doc_id), "org_id": org, "reprocess": True})
        return {"document_id": str(doc_id), "status": "uploaded"}

    @app.post("/v1/search", tags=["search"])
    async def search(org: OrgId, body: SearchIn) -> dict[str, Any]:
        """Hybrid search (vector + keyword, reciprocal rank fusion) with cross-encoder rerank."""
        def run() -> list[dict[str, Any]]:
            with rt.factory() as s:
                return hybrid_search(s, models, org_id=org, query=body.query,
                                     document_ids=[str(d) for d in body.document_ids] if body.document_ids else None,
                                     chunk_type=body.chunk_type, k=body.k, rerank=body.rerank)
        return {"query": body.query, "results": await asyncio.to_thread(run)}

    @app.get("/v1/chunks/{chunk_id}", tags=["search"])
    def get_chunk(org: OrgId, chunk_id: uuid.UUID) -> dict[str, Any]:
        with rt.factory() as s:
            row = s.execute(text("""SELECT c.id, c.document_id, c.chunk_type, c.section, c.page_start, c.page_end, c.bbox,
                                           c.content, d.filename FROM chunks c JOIN documents d ON d.id = c.document_id
                                    WHERE c.id = :i AND c.org_id = :o"""), {"i": chunk_id, "o": org}).mappings().first()
        if row is None:
            raise HTTPException(404, "chunk not found")
        return dict(row)

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    return create_app()
