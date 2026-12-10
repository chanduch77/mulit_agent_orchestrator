"""analytics service: computes metrics on demand and when prices/fundamentals change (events).
Owns schema `analytics`. Reads prices from market-data and facts from fundamentals over HTTP."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from analytics import engine
from py_common.background import SqsConsumer
from py_common.correlation import CorrelationIdMiddleware
from py_common.events import EventEnvelope
from py_common.health import health_router
from py_common.http import ServiceClient
from py_common.logging import configure_logging
from py_common.outbox import IdempotentConsumer
from py_common.runtime import ServiceRuntime
from py_common.settings import ServiceSettings
from py_common.telemetry import setup_telemetry

log = logging.getLogger("analytics")
_PKG = Path(__file__).resolve().parent
MIGRATIONS = _PKG / "_migrations" if (_PKG / "_migrations").is_dir() else _PKG.parents[1] / "migrations"
DEFAULT_WINDOWS = [1, 3, 5, 10]


class AnalyticsSettings(ServiceSettings):
    service_name: str = "analytics"
    db_schema: str | None = "analytics"
    market_data_url: str = "http://market-data:8001"
    fundamentals_url: str = "http://fundamentals:8002"
    events_queue: str | None = None         # analytics-events (prices.updated, fundamentals.updated)
    benchmark_ticker: str = "SPY"


class CalcIn(BaseModel):
    op: engine.CalcOp
    values: dict[str, Any] = Field(description="see the op's formula, e.g. cagr: start_value, end_value, years")


def _d(v: Any) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


class Inputs:
    """Fetches what the engine needs for one company."""

    def __init__(self, market: ServiceClient, fundamentals: ServiceClient) -> None:
        self.market, self.fundamentals = market, fundamentals

    async def company(self, ticker: str) -> dict[str, Any]:
        r = await self.market.get(f"/v1/companies/{ticker}")
        if r.status_code == 404:
            raise HTTPException(404, f"unknown ticker {ticker.upper()}")
        r.raise_for_status()
        out: dict[str, Any] = r.json()
        return out

    async def prices(self, ticker: str) -> tuple[list[engine.Point], list[engine.Point], str | None]:
        r = await self.market.get(f"/v1/companies/{ticker}/prices")
        r.raise_for_status()
        body = r.json()
        adj = [(_d(x["date"]), float(x["adj_close"])) for x in body["rows"]]
        raw = [(_d(x["date"]), float(x["close"])) for x in body["rows"]]
        return adj, raw, body.get("source")

    async def splits(self, ticker: str) -> list[tuple[date, float]]:
        r = await self.market.get(f"/v1/companies/{ticker}/corporate-actions")
        r.raise_for_status()
        return [(_d(a["action_date"]), float(a["value"])) for a in r.json() if a["action_type"] == "split"]

    async def facts(self, ticker: str) -> tuple[dict[str, list[dict[str, Any]]], str]:
        try:
            r = await self.fundamentals.get(f"/v1/companies/{ticker}/facts", timeout=60)
        except Exception as e:  # noqa: BLE001 - degrade: price metrics still work without fundamentals
            log.warning("fundamentals unavailable", extra={"ticker": ticker, "error": str(e)})
            return {}, "unavailable"
        if r.status_code != 200:
            return {}, f"http_{r.status_code}"
        body = r.json()
        out: dict[str, list[dict[str, Any]]] = {}
        for f in body["facts"]:
            f = {**f, "period_end": _d(f["period_end"]), "filed_at": _d(f["filed_at"]) if f.get("filed_at") else None}
            out.setdefault(f["metric"], []).append(f)
        return out, body.get("status", "ok")


def store(s: Session, company_id: int, ticker: str, as_of: date, results: list[engine.MetricResult]) -> None:
    rows = [{"c": company_id, "t": ticker, "m": r.metric, "w": r.window_years, "a": as_of, "v": r.value,
             "i": json.dumps(r.inputs, default=str), "iss": json.dumps(r.issues), "q": r.quality} for r in results]
    if rows:
        s.execute(text("""
            INSERT INTO metrics (company_id, ticker, metric, window_years, as_of_date, value, inputs, issues, quality_status)
            VALUES (:c, :t, :m, :w, :a, :v, CAST(:i AS jsonb), CAST(:iss AS jsonb), :q)
            ON CONFLICT (company_id, metric, window_years, as_of_date) DO UPDATE
              SET value = EXCLUDED.value, inputs = EXCLUDED.inputs, issues = EXCLUDED.issues,
                  quality_status = EXCLUDED.quality_status, computed_at = now()"""), rows)


def create_app(settings: AnalyticsSettings | None = None, market: ServiceClient | None = None,
               fundamentals: ServiceClient | None = None) -> FastAPI:
    settings = settings or AnalyticsSettings()
    configure_logging(settings.service_name, settings.log_level)
    rt = ServiceRuntime(settings, MIGRATIONS)
    market = market or ServiceClient(settings.market_data_url, service="market-data", timeout=30)
    fundamentals = fundamentals or ServiceClient(settings.fundamentals_url, service="fundamentals", timeout=60)
    inputs = Inputs(market, fundamentals)

    async def compute(ticker: str, windows: list[int], benchmark: bool = True) -> dict[str, Any]:
        c = await inputs.company(ticker)
        today = datetime.now(UTC).date()
        (adj, raw, source), splits, (facts, facts_status) = await asyncio.gather(
            inputs.prices(c["ticker"]), inputs.splits(c["ticker"]), inputs.facts(c["ticker"]))
        results = engine.price_metrics(adj, raw, splits, windows, today, source)
        results += engine.fundamental_metrics(facts, splits, windows)
        results += engine.latest_margins(facts)
        if benchmark and c["ticker"] != settings.benchmark_ticker:
            with contextlib.suppress(Exception):
                b_adj, _, b_src = await inputs.prices(settings.benchmark_ticker)
                for y in windows:
                    tsr = next((r for r in results if r.metric == "tsr_cagr" and r.window_years == y), None)
                    if tsr is None or tsr.value is None or not b_adj:
                        continue
                    # same dates as the company's window, so the comparison is like for like
                    start, end = _d(tsr.inputs["start_date"]), _d(tsr.inputs["end_date"])
                    b_pts = [p for p in b_adj if start <= p[0] <= end]
                    b = engine.series_cagr("benchmark_tsr_cagr", b_pts, y, {"benchmark": settings.benchmark_ticker,
                                                                             "price_source": b_src})
                    results.append(b)
                    if b.value is not None:
                        results.append(engine.MetricResult(
                            "excess_tsr_cagr", y, tsr.value - b.value, tsr.quality,
                            {"formula": "tsr_cagr - benchmark_tsr_cagr", "tsr_cagr": tsr.value,
                             "benchmark_tsr_cagr": b.value, "benchmark": settings.benchmark_ticker}))
        as_of = max(adj)[0] if adj else today
        with rt.factory() as s, s.begin():
            store(s, c["id"], c["ticker"], as_of, results)
            rt.emit(s, "metrics.computed", {"company_id": c["id"], "ticker": c["ticker"], "as_of": as_of.isoformat(),
                                            "metrics": len(results)})
        latest = {f"latest_{m}": {"value": float(rows[-1]["value"]), "period_end": rows[-1]["period_end"].isoformat(),
                                  "fiscal_year": rows[-1].get("fiscal_year"), "unit": rows[-1]["unit"],
                                  "source_ref": rows[-1].get("source_ref")}
                  for m, rows in facts.items() if rows}
        return {"ticker": c["ticker"], "company_id": c["id"], "name": c["name"], "exchange": c["exchange"],
                "as_of": as_of.isoformat(), "price_source": source, "price_history_days": len(adj),
                "fundamentals_status": facts_status, "metrics": [r.as_dict() for r in results], "latest": latest}

    # -------------------------------------------------------- events: mark dirty, recompute in a loop
    def on_event(s: Session, event: EventEnvelope) -> None:
        p = event.payload
        if event.type == "fundamentals.updated" or (event.type == "prices.updated" and p.get("scope") == "ticker"):
            s.execute(text("""INSERT INTO recompute_queue (company_id, ticker, reason) VALUES (:c, :t, :r)
                              ON CONFLICT (company_id) DO UPDATE SET reason = EXCLUDED.reason, queued_at = now()"""),
                      {"c": p["company_id"], "t": p.get("ticker"), "r": event.type})
        elif event.type == "prices.updated":
            # whole-market refresh: recompute companies analytics has already been asked about
            s.execute(text("""INSERT INTO recompute_queue (company_id, ticker, reason)
                              SELECT DISTINCT company_id, ticker, 'prices.updated' FROM metrics
                              ON CONFLICT (company_id) DO NOTHING"""))

    async def drain_queue(stop: asyncio.Event) -> None:
        while not stop.is_set():
            with rt.factory() as s:
                row = s.execute(text("SELECT company_id, ticker FROM recompute_queue ORDER BY queued_at LIMIT 1")).first()
            if row is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=5)
                continue
            try:
                await compute(row.ticker, DEFAULT_WINDOWS)
            except Exception:
                log.exception("recompute failed", extra={"ticker": row.ticker})
            with rt.factory() as s, s.begin():
                s.execute(text("DELETE FROM recompute_queue WHERE company_id = :c"), {"c": row.company_id})

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt.start()
        if settings.events_queue:
            consumer = SqsConsumer(settings.events_queue, IdempotentConsumer(rt.factory, rt.processed), on_event,
                                   region=settings.aws_region, endpoint_url=settings.aws_endpoint_url)
            rt.background.start(consumer.run(rt.background.stop))
        rt.background.start(drain_queue(rt.background.stop))
        yield
        await market.aclose()
        await fundamentals.aclose()
        await rt.stop()

    app = FastAPI(title="analytics", version="1.0.0", lifespan=lifespan)
    app.state.rt = rt
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"postgres": rt.db_ready}))

    @app.get("/v1/companies/{ticker}/metrics", tags=["metrics"])
    async def company_metrics(ticker: str, windows: Annotated[str, Query(pattern=r"^\d{1,2}(,\d{1,2})*$")] = "1,3,5,10",
                              benchmark: bool = True) -> dict[str, Any]:
        """TSR / price CAGR (with S&P 500 benchmark and excess return), revenue / net income / EPS /
        operating income / cash-flow CAGRs, and margins, each with inputs and a quality status."""
        ws = sorted({int(w) for w in windows.split(",") if 0 < int(w) <= 30})
        return await compute(ticker, ws, benchmark)

    @app.get("/v1/peer-groups/{name}/metrics", tags=["metrics"])
    async def group_metrics(name: str, window: Annotated[int, Query(ge=1, le=30)] = 5) -> dict[str, Any]:
        r = await market.get(f"/v1/peer-groups/{name}")
        if r.status_code == 404:
            raise HTTPException(404, f"unknown peer group {name!r}")
        r.raise_for_status()
        group = r.json()
        results = await asyncio.gather(*(compute(t, [window]) for t in group["tickers"]), return_exceptions=True)
        rows, errors = [], {}
        for t, res in zip(group["tickers"], results, strict=True):
            if isinstance(res, BaseException):
                errors[t] = str(res)
                continue
            m = {x["metric"]: x for x in res["metrics"] if x["window_years"] in (window, 0)}
            rows.append({"ticker": t, "name": res["name"], **{k: v["value"] for k, v in m.items()},
                         "quality": {k: v["quality_status"] for k, v in m.items()}})
        keys = ("tsr_cagr", "price_cagr", "revenue_cagr", "net_income_cagr", "eps_diluted_cagr", "excess_tsr_cagr")
        medians = {k: engine.median([r[k] for r in rows if r.get(k) is not None]) for k in keys}
        return {"group": group["name"], "window_years": window, "companies": rows, "median": medians, "errors": errors}

    @app.post("/v1/calc", tags=["calculator"])
    def calc(body: CalcIn) -> dict[str, Any]:
        """Deterministic calculator used by the agent (it never does arithmetic itself)."""
        try:
            return {**engine.calculate(body.op, body.values), "inputs": body.values}
        except (ValueError, TypeError) as e:
            raise HTTPException(422, str(e)) from e

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    return create_app()
