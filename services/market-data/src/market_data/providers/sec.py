"""SEC EDGAR: the list of every exchange-listed US registrant (free, official, updated daily)."""
from __future__ import annotations

from typing import Any

import httpx

from market_data.providers import ListedCompany, ProviderError, canonical_ticker

TICKERS_EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
EXCHANGES = {"NYSE": "NYSE", "Nasdaq": "NASDAQ"}


def parse_universe(body: dict[str, Any]) -> list[ListedCompany]:
    """Keep NYSE and Nasdaq listings only (drops OTC, CBOE and unlisted)."""
    fields = body["fields"]
    i_cik, i_name, i_ticker, i_exch = (fields.index(k) for k in ("cik", "name", "ticker", "exchange"))
    out: dict[str, ListedCompany] = {}
    for row in body["data"]:
        exch = EXCHANGES.get(row[i_exch] or "")
        if exch is None or not row[i_ticker]:
            continue
        ticker = canonical_ticker(row[i_ticker])
        out.setdefault(ticker, ListedCompany(ticker=ticker, name=str(row[i_name]).strip(),
                                             cik=int(row[i_cik]), exchange=exch))
    return sorted(out.values(), key=lambda c: c.ticker)


def fetch_universe(user_agent: str, client: httpx.Client | None = None) -> list[ListedCompany]:
    if not user_agent:
        raise ProviderError("SEC_USER_AGENT is required by SEC fair-access rules")
    c = client or httpx.Client(timeout=60)
    r = c.get(TICKERS_EXCHANGE_URL, headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
    if r.status_code != 200:
        raise ProviderError(f"SEC ticker list returned HTTP {r.status_code}")
    return parse_universe(r.json())
