from typing import Any

import pymupdf as _pymupdf

from documents.detect import detect
from documents.parsing import chunk_elements, context_prefix, parse_pdf, render_page_png

pymupdf: Any = _pymupdf


def make_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Financial Highlights", fontsize=20)
    page.insert_text((72, 110), "Tapestry, Inc. (NYSE: TPR) annual report for the fiscal year ended June 28, 2025.",
                     fontsize=10)
    page.insert_text((72, 126), "Revenue increased to $7,010.6 million, up 5% from the prior year.", fontsize=10)
    # a 3x3 ruled table
    x0, y0, w, h = 72, 200, 150, 20
    rows = [["Metric", "FY2025", "FY2024"], ["Revenue", "7,010.6", "6,671.2"], ["Net income", "(183.2)", "816.0"]]
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            rect = pymupdf.Rect(x0 + c * w, y0 + r * h, x0 + (c + 1) * w, y0 + (r + 1) * h)
            page.draw_rect(rect, color=(0, 0, 0), width=0.8)
            page.insert_text((rect.x0 + 4, rect.y1 - 6), cell, fontsize=9)
    page2 = doc.new_page()
    page2.insert_text((72, 72), "Risk Factors", fontsize=20)
    page2.insert_text((72, 110), "Demand for handbags may decline.", fontsize=10)
    data: bytes = doc.tobytes()
    doc.close()
    return data


def test_parse_and_chunk_keeps_tables_whole_and_tracks_sections() -> None:
    parsed = parse_pdf(make_pdf())
    assert parsed.page_count == 2 and not parsed.scanned
    chunks = chunk_elements(parsed.elements)
    tables = [c for c in chunks if c.chunk_type == "table"]
    assert len(tables) == 1
    assert "| Revenue | 7,010.6 | 6,671.2 |" in tables[0].content
    assert tables[0].table_rows[0] == ["Metric", "FY2025", "FY2024"]
    texts = [c for c in chunks if c.chunk_type == "text"]
    assert any("Revenue increased" in c.content and c.section == "Financial Highlights" for c in texts)
    assert any(c.section == "Risk Factors" and c.page_start == 2 for c in texts)
    assert all(c.bboxes and c.bboxes[0]["page"] == c.page_start for c in chunks)
    # the table's numbers are not duplicated into text chunks
    assert not any("6,671.2" in c.content for c in texts)


def test_detect_ticker_type_and_fiscal_year() -> None:
    det = detect("Tapestry, Inc. (NYSE: TPR) annual report for the fiscal year ended June 28, 2025.")
    assert det.ticker_candidates == ["TPR"] and det.doc_type == "annual_report" and det.fiscal_year == 2025
    assert detect("UNITED STATES SECURITIES AND EXCHANGE COMMISSION FORM 10-K").doc_type == "10k"
    assert detect("Dear Shareholders, this year...").doc_type == "shareholder_letter"


def test_context_prefix_and_page_render() -> None:
    assert context_prefix("Tapestry, Inc.", "10k", 2025, "Risk Factors", 12) == \
        "Tapestry, Inc. | 10k | FY2025 | Risk Factors | page 12"
    assert render_page_png(make_pdf(), 1).startswith(b"\x89PNG")


def test_large_text_is_split_with_overlap() -> None:
    from documents.parsing import Element
    els = [Element(1, "text", f"Sentence number {i} about revenue and margins. " * 5, (0, i, 10, i + 1), "S")
           for i in range(200)]
    chunks = chunk_elements(els, target_tokens=200)
    assert len(chunks) > 5
    assert chunks[0].content.split("\n")[-1].strip() == chunks[1].content.split("\n")[0].strip()  # overlap
