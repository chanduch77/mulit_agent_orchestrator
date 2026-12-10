"""Massive (formerly Polygon.io): one call returns every US stock's bar for one day.

Free plan: 5 calls/minute, about 2 years of history, previous trading day onwards (no same-day).
Grouped bars are requested unadjusted; splits/dividends come from the reference endpoints so the
service can adjust closes itself for total return.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx

from market_data.providers import Bar, CorporateAction, MinInterval, ProviderError, canonical_ticker, dec


class MassiveClient:
    name = "massive"

    def __init__(self, api_key: str, base_url: str = "https://api.massive.com",
                 min_interval_s: float = 12.5, client: httpx.Client | None = None,
                 limiter: MinInterval | None = None) -> None:
        if not api_key:
            raise ProviderError("MASSIVE_API_KEY is not set")
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.http = client or httpx.Client(timeout=60)
        self.limiter = limiter or MinInterval(min_interval_s)

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.limiter.wait()
        r = self.http.get(url, params={**(params or {}), "apiKey": self._key})
        if r.status_code == 429:
            raise ProviderError("Massive rate limit hit (free plan: 5 calls/minute)")
        if r.status_code != 200:
            raise ProviderError(f"Massive returned HTTP {r.status_code}: {r.text[:200]}")
        body: dict[str, Any] = r.json()
        if body.get("status") == "ERROR":
            raise ProviderError(f"Massive error: {body.get('error') or body.get('message')}")
        return body

    def grouped_daily(self, day: date) -> list[Bar]:
        body = self._get(f"{self.base_url}/v2/aggs/grouped/locale/us/market/stocks/{day.isoformat()}",
                         {"adjusted": "false"})
        return parse_grouped(body, day)

    def _paged(self, url: str, params: dict[str, Any], max_pages: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        body = self._get(url, params)
        rows.extend(body.get("results") or [])
        pages = 1
        while body.get("next_url") and pages < max_pages:
            body = self._get(str(body["next_url"]))
            rows.extend(body.get("results") or [])
            pages += 1
        return rows

    def dividends(self, since: date, ticker: str | None = None, max_pages: int = 200) -> list[CorporateAction]:
        params: dict[str, Any] = {"ex_dividend_date.gte": since.isoformat(), "limit": 1000, "order": "asc",
                                  "sort": "ex_dividend_date"}
        if ticker:
            params["ticker"] = ticker.replace("-", ".")
        return parse_dividends(self._paged(f"{self.base_url}/v3/reference/dividends", params, max_pages))

    def splits(self, since: date, ticker: str | None = None, max_pages: int = 50) -> list[CorporateAction]:
        params: dict[str, Any] = {"execution_date.gte": since.isoformat(), "limit": 1000, "order": "asc",
                                  "sort": "execution_date"}
        if ticker:
            params["ticker"] = ticker.replace("-", ".")
        return parse_splits(self._paged(f"{self.base_url}/v3/reference/splits", params, max_pages))


def parse_grouped(body: dict[str, Any], day: date) -> list[Bar]:
    bars: list[Bar] = []
    for r in body.get("results") or []:
        if r.get("c") is None or not r.get("T"):
            continue
        # 't' is the bar's start in ms UTC; grouped results are all for `day`
        d = datetime.fromtimestamp(r["t"] / 1000, tz=UTC).date() if r.get("t") else day
        close = dec(r["c"])
        assert close is not None
        bars.append(Bar(ticker=canonical_ticker(r["T"]), trade_date=d if abs((d - day).days) <= 1 else day,
                        open=dec(r.get("o")), high=dec(r.get("h")), low=dec(r.get("l")), close=close,
                        adj_close=None, volume=int(r["v"]) if r.get("v") is not None else None))
    return bars


def parse_dividends(rows: list[dict[str, Any]]) -> list[CorporateAction]:
    out = []
    for r in rows:
        amount = dec(r.get("cash_amount"))
        if not r.get("ticker") or not r.get("ex_dividend_date") or amount is None or amount <= 0:
            continue
        if (r.get("currency") or "USD") != "USD":
            continue
        out.append(CorporateAction(ticker=canonical_ticker(r["ticker"]),
                                   action_date=date.fromisoformat(r["ex_dividend_date"]),
                                   action_type="dividend", value=amount))
    return out


def parse_splits(rows: list[dict[str, Any]]) -> list[CorporateAction]:
    out = []
    for r in rows:
        frm, to = dec(r.get("split_from")), dec(r.get("split_to"))
        if not r.get("ticker") or not r.get("execution_date") or not frm or not to:
            continue
        out.append(CorporateAction(ticker=canonical_ticker(r["ticker"]),
                                   action_date=date.fromisoformat(r["execution_date"]),
                                   action_type="split", value=to / frm))
    return out
