"""Cheap, deterministic detection of document type, ticker and fiscal year from the first pages.
The ticker is only trusted after market-data confirms it exists."""
from __future__ import annotations

import re
from dataclasses import dataclass

DOC_TYPES: list[tuple[str, re.Pattern[str]]] = [
    ("10k", re.compile(r"\bFORM\s+10-K\b", re.I)),
    ("10q", re.compile(r"\bFORM\s+10-Q\b", re.I)),
    ("transcript", re.compile(r"\b(earnings (conference )?call|operator:|question-and-answer session)\b", re.I)),
    ("shareholder_letter", re.compile(r"\b(dear (fellow )?(shareholders|stockholders|shareowners)"
                                      r"|letter to (our )?shareholders)\b", re.I)),
    ("annual_report", re.compile(r"\bannual report\b", re.I)),
    ("presentation", re.compile(r"\b(investor (day|presentation)|forward-looking statements.*slide)\b", re.I)),
]

TICKER_PATTERNS = [
    re.compile(r"\((?:NYSE|NASDAQ|Nasdaq|NasdaqGS|NYSE American)\s*:\s*([A-Z]{1,5}(?:[.-][A-Z])?)\)"),
    re.compile(r"\b(?:NYSE|NASDAQ|Nasdaq)\s*:\s*([A-Z]{1,5}(?:[.-][A-Z])?)\b"),
    re.compile(r"Trading\s+Symbol\(?s?\)?\s+.*?\b([A-Z]{1,5})\b\s+(?:The\s+)?"
               r"(?:New York Stock Exchange|NYSE|Nasdaq|NASDAQ)", re.S),
]
FY_PATTERNS = [
    re.compile(r"fiscal\s+year\s+ended\s+([A-Z][a-z]+\s+\d{1,2},\s+(\d{4}))", re.I),
    re.compile(r"\bfiscal\s+(?:year\s+)?(\d{4})\b", re.I),
    re.compile(r"\bFY\s?'?(\d{4})\b"),
]


@dataclass(frozen=True)
class Detected:
    doc_type: str
    ticker_candidates: list[str]
    fiscal_year: int | None


def detect(first_pages: str) -> Detected:
    head = first_pages[:20000]
    doc_type = next((name for name, rx in DOC_TYPES if rx.search(head)), "other")
    tickers: list[str] = []
    for rx in TICKER_PATTERNS:
        for m in rx.finditer(head):
            t = m.group(1).replace(".", "-").upper()
            if t not in tickers:
                tickers.append(t)
    fy = None
    for rx in FY_PATTERNS:
        fm = rx.search(head)
        if fm:
            year = int(fm.group(fm.lastindex or 1)[-4:])
            if 1990 <= year <= 2100:
                fy = year
                break
    return Detected(doc_type, tickers[:5], fy)
