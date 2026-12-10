"""Tiingo end-of-day prices: decades of history with split+dividend adjusted closes.

Free plan: ~1,000 requests/day, 50/hour and a cap on distinct symbols per month (500), enforced by
the service via `provider_symbol_usage`. Personal/internal use; commercial use needs a paid plan.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import httpx

from market_data.providers import Bar, CorporateAction, MinInterval, ProviderError, canonical_ticker, dec


class TiingoClient:
    name = "tiingo"

    def __init__(self, api_key: str, base_url: str = "https://api.tiingo.com",
                 client: httpx.Client | None = None, min_interval_s: float = 1.0) -> None:
        if not api_key:
            raise ProviderError("TIINGO_API_KEY is not set")
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.http = client or httpx.Client(timeout=60)
        self.limiter = MinInterval(min_interval_s)

    def history(self, ticker: str, start: date, end: date | None = None) -> tuple[list[Bar], list[CorporateAction]]:
        self.limiter.wait()
        params: dict[str, Any] = {"startDate": start.isoformat()}
        if end:
            params["endDate"] = end.isoformat()
        r = self.http.get(f"{self.base_url}/tiingo/daily/{ticker.lower()}/prices", params=params,
                          headers={"Authorization": f"Token {self._key}", "Content-Type": "application/json"})
        if r.status_code == 404:
            raise ProviderError(f"Tiingo has no prices for {ticker}")
        if r.status_code != 200:
            raise ProviderError(f"Tiingo returned HTTP {r.status_code}: {r.text[:200]}")
        body = r.json()
        if not isinstance(body, list):
            raise ProviderError(f"Tiingo returned an unexpected body: {str(body)[:200]}")
        return parse_history(canonical_ticker(ticker), body)


def parse_history(ticker: str, rows: list[dict[str, Any]]) -> tuple[list[Bar], list[CorporateAction]]:
    bars: list[Bar] = []
    actions: list[CorporateAction] = []
    for r in rows:
        d = date.fromisoformat(str(r["date"])[:10])
        close = dec(r.get("close"))
        if close is None:
            continue
        bars.append(Bar(ticker=ticker, trade_date=d, open=dec(r.get("open")), high=dec(r.get("high")),
                        low=dec(r.get("low")), close=close, adj_close=dec(r.get("adjClose")),
                        volume=int(r["volume"]) if r.get("volume") is not None else None))
        div = dec(r.get("divCash"))
        if div and div > 0:
            actions.append(CorporateAction(ticker, d, "dividend", div))
        split = dec(r.get("splitFactor"))
        if split and split != Decimal(1):
            actions.append(CorporateAction(ticker, d, "split", split))
    return bars, actions
