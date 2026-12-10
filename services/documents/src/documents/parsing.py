"""PDF -> page elements (text blocks with section headings, tables) -> chunks.

Layout-aware enough for financial PDFs: tables are detected per page and never split; body text is
grouped under the nearest heading; every chunk keeps its pages and bounding boxes for highlighting.
Docling (richer layout) and Textract (scanned PDFs) are the AWS-side parsers in docs/RAG_SPEC.md.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Any

import pymupdf as _pymupdf

pymupdf: Any = _pymupdf          # partially typed library: keep calls dynamic
CHARS_PER_TOKEN = 4
TARGET_TOKENS = 1000
OVERLAP = 0.12
MIN_CHARS_PER_PAGE = 40          # below this on average the PDF is treated as scanned (needs OCR)


@dataclass
class Element:
    page: int                    # 1-based
    kind: str                    # text | table | heading
    text: str
    bbox: tuple[float, float, float, float]
    section: str | None = None
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class Chunk:
    index: int
    chunk_type: str              # text | table
    section: str | None
    page_start: int
    page_end: int
    content: str
    bboxes: list[dict[str, Any]]
    table_rows: list[list[str]] = field(default_factory=list)


@dataclass
class ParsedDocument:
    page_count: int
    elements: list[Element]
    scanned: bool
    first_pages_text: str


def _inside(b: tuple[float, float, float, float], area: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = b
    ax0, ay0, ax1, ay1 = area
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return ax0 <= cx <= ax1 and ay0 <= cy <= ay1


def table_markdown(rows: list[list[str]]) -> str:
    clean = [[(c or "").replace("\n", " ").replace("|", "/").strip() for c in r] for r in rows if any(r)]
    if not clean:
        return ""
    width = max(len(r) for r in clean)
    clean = [r + [""] * (width - len(r)) for r in clean]
    head, body = clean[0], clean[1:]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def parse_pdf(data: bytes) -> ParsedDocument:
    doc = pymupdf.open(stream=data, filetype="pdf")
    elements: list[Element] = []
    total_chars = 0
    sizes: list[float] = []
    raw_blocks: list[tuple[int, list[dict[str, Any]], list[tuple[float, float, float, float]]]] = []
    try:
        for pno, page in enumerate(doc, start=1):
            table_areas: list[tuple[float, float, float, float]] = []
            try:
                tables = page.find_tables().tables
            except Exception:  # noqa: BLE001 - table detection is best effort per page
                tables = []
            for t in tables:
                rows = [[str(c) if c is not None else "" for c in row] for row in t.extract()]
                if len(rows) < 2 or max(len(r) for r in rows) < 2:
                    continue
                bbox = tuple(float(v) for v in t.bbox)
                table_areas.append(bbox)  # type: ignore[arg-type]
                elements.append(Element(pno, "table", table_markdown(rows), bbox, rows=rows))  # type: ignore[arg-type]
            blocks = page.get_text("dict")["blocks"]
            raw_blocks.append((pno, blocks, table_areas))
            for b in blocks:
                for line in b.get("lines", []):
                    for span in line.get("spans", []):
                        if span.get("text", "").strip():
                            sizes.append(float(span["size"]))
                            total_chars += len(span["text"])
        body_size = statistics.median(sizes) if sizes else 10.0
        for pno, blocks, table_areas in raw_blocks:
            for b in blocks:
                if b.get("type") != 0:
                    continue
                bbox = tuple(float(v) for v in b["bbox"])
                if any(_inside(bbox, a) for a in table_areas):  # type: ignore[arg-type]
                    continue
                spans = [s for line in b.get("lines", []) for s in line.get("spans", [])]
                text = " ".join(" ".join(s["text"] for s in line.get("spans", [])).strip()
                                for line in b.get("lines", [])).strip()
                text = re.sub(r"\s+", " ", text)
                if not text:
                    continue
                max_size = max((float(s["size"]) for s in spans), default=body_size)
                bold = all("bold" in str(s.get("font", "")).lower() or (int(s.get("flags", 0)) & 16) for s in spans)
                is_heading = len(text) <= 120 and (max_size >= body_size * 1.2 or (bold and len(text) <= 80)) \
                    and not text.endswith(".")
                elements.append(Element(pno, "heading" if is_heading else "text", text, bbox))  # type: ignore[arg-type]
        page_count = doc.page_count
        first = " ".join(e.text for e in elements if e.page <= 3)[:20000]
    finally:
        doc.close()
    elements.sort(key=lambda e: (e.page, e.bbox[1], e.bbox[0]))
    section = None
    for e in elements:
        if e.kind == "heading":
            section = e.text[:200]
        e.section = section
    scanned = page_count > 0 and total_chars / page_count < MIN_CHARS_PER_PAGE
    return ParsedDocument(page_count, elements, scanned, first)


def _bbox(e: Element) -> dict[str, Any]:
    return {"page": e.page, "x0": round(e.bbox[0], 1), "y0": round(e.bbox[1], 1),
            "x1": round(e.bbox[2], 1), "y1": round(e.bbox[3], 1)}


def chunk_elements(elements: list[Element], target_tokens: int = TARGET_TOKENS, overlap: float = OVERLAP) -> list[Chunk]:
    """Structure first (section changes end a chunk), then size (~target tokens, ~12% overlap).
    Tables are always their own chunk."""
    target = target_tokens * CHARS_PER_TOKEN
    chunks: list[Chunk] = []
    buf: list[Element] = []

    def flush() -> None:
        nonlocal buf
        if not buf:
            return
        content = "\n".join(e.text for e in buf).strip()
        if content:
            chunks.append(Chunk(len(chunks), "text", buf[0].section, buf[0].page, buf[-1].page, content,
                                [_bbox(e) for e in buf]))
        # carry the tail of this chunk into the next one (overlap)
        keep: list[Element] = []
        size = 0
        for e in reversed(buf):
            # always carry the last block when it is small enough; then fill the overlap budget
            budget = target * 0.3 if not keep else target * overlap
            if size + len(e.text) > budget:
                break
            keep.insert(0, e)
            size += len(e.text)
        buf = keep if keep and len(keep) < len(buf) else []

    for e in elements:
        if e.kind == "table":
            flush()
            buf = []
            if e.text:
                chunks.append(Chunk(len(chunks), "table", e.section, e.page, e.page, e.text, [_bbox(e)], e.rows))
            continue
        if buf and e.section != buf[-1].section:
            flush()
            buf = []
        buf.append(e)
        if sum(len(x.text) for x in buf) >= target:
            flush()
    flush()
    return chunks


def context_prefix(company: str | None, doc_type: str | None, fiscal_year: int | None, section: str | None,
                   page: int) -> str:
    """Contextual retrieval: what the chunk is about, prepended before embedding."""
    parts = [company or "unknown company", doc_type or "document",
             f"FY{fiscal_year}" if fiscal_year else "FY unknown", section or "", f"page {page}"]
    return " | ".join(p for p in parts if p)


def render_page_png(data: bytes, page: int, dpi: int = 110) -> bytes:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        if not 1 <= page <= doc.page_count:
            raise IndexError(page)
        png: bytes = doc[page - 1].get_pixmap(dpi=dpi).tobytes("png")
        return png
    finally:
        doc.close()
