"""fundamentals service: annual financial facts from SEC EDGAR for every NYSE/Nasdaq registrant.
Owns schema `fundamentals`. Company identity (ticker -> company id + CIK) comes from market-data."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from fundamentals.sec import METRICS, Fact, SecClient, parse_company_facts
from py_common.correlation import CorrelationIdMiddleware
from py_common.health import health_router
from py_common.http import ServiceClient
from py_common.logging import configure_logging
from py_common.runtime import ServiceRuntime
from py_common.settings import ServiceSettings
from py_common.telemetry import setup_telemetry

log = logging.getLogger("fundamentals")
_PKG = Path(__file__).resolve().parent
MIGRATIONS = _PKG / "_migrations" if (_PKG / "_migrations").is_dir() else _PKG.parents[1] / "migrations"


class FundamentalsSettings(ServiceSettings):
    service_name: str = "fundamentals"
    db_schema: str | None = "fundamentals"
    sec_user_agent: str = ""
    market_data_url: str = "http://market-data:8001"
    refresh_after_hours: int = Field(default=24, ge=1)


class FactOut(BaseModel):
    metric: str
    fiscal_year: int
    period_type: str
    period_start: date | None
    period_end: date
    value: float
    unit: str
    source: str
    source_ref: str | None
    source_tag: str | None
    filed_at: date | None
    is_restated: bool


class CompanyFacts(BaseModel):
    ticker: str
    company_id: int
    cik: int | None
    fetched_at: datetime | None
    status: str
    facts: list[FactOut]


# ------------------------------------------------------------------ persistence
def store_facts(s: Session, company_id: int, facts: list[Fact]) -> int:
    rows = [{"cid": company_id, "m": f.metric, "fy": f.fiscal_year, "ps": f.period_start, "pe": f.period_end,
             "v": f.value, "u": f.unit, "ref": f.source_ref, "tag": f.source_tag, "filed": f.filed_at,
             "r": f.is_restated} for f in facts]
    if rows:
        s.execute(text("""
            INSERT INTO financial_facts (company_id, metric, period_type, fiscal_year, fiscal_period, period_start,
                                         period_end, value, unit, source, source_ref, source_tag, filed_at, is_restated)
            VALUES (:cid, :m, 'FY', :fy, 'FY', :ps, :pe, :v, :u, 'sec_edgar', :ref, :tag, :filed, :r)
            ON CONFLICT (company_id, metric, period_type, period_end, source) DO UPDATE
              SET value = EXCLUDED.value, fiscal_year = EXCLUDED.fiscal_year, period_start = EXCLUDED.period_start,
                  source_ref = EXCLUDED.source_ref, source_tag = EXCLUDED.source_tag, filed_at = EXCLUDED.filed_at,
                  is_restated = EXCLUDED.is_restated, ingested_at = now()"""), rows)
    return len(rows)


def set_status(s: Session, company_id: int, ticker: str, cik: int, status: str, n: int, error: str | None) -> None:
    s.execute(text("""
        INSERT INTO fetch_status (company_id, ticker, cik, fetched_at, status, facts, error)
        VALUES (:c, :t, :k, now(), :s, :n, :e)
        ON CONFLICT (company_id) DO UPDATE SET ticker = EXCLUDED.ticker, cik = EXCLUDED.cik,
          fetched_at = now(), status = EXCLUDED.status, facts = EXCLUDED.facts, error = EXCLUDED.error"""),
              {"c": company_id, "t": ticker, "k": cik, "s": status, "n": n, "e": error})


def read_facts(s: Session, company_id: int, metrics: list[str] | None) -> list[dict[str, Any]]:
    rows = s.execute(text("""
        SELECT metric, fiscal_year, period_type, period_start, period_end, value, unit, source, source_ref,
               source_tag, filed_at, is_restated
        FROM financial_facts WHERE company_id = :c
          AND (CAST(:m AS text[]) IS NULL OR metric = ANY(CAST(:m AS text[])))
        ORDER BY metric, period_end"""), {"c": company_id, "m": metrics}).mappings()
    return [dict(r) for r in rows]


def get_status(s: Session, company_id: int) -> dict[str, Any] | None:
    row = s.execute(text("SELECT * FROM fetch_status WHERE company_id = :c"), {"c": company_id}).mappings().first()
    return dict(row) if row else None


# ------------------------------------------------------------------ app
def create_app(settings: FundamentalsSettings | None = None, sec: SecClient | None = None,
               market: ServiceClient | None = None) -> FastAPI:
    settings = settings or FundamentalsSettings()
    configure_logging(settings.service_name, settings.log_level)
    rt = ServiceRuntime(settings, MIGRATIONS)
    market = market or ServiceClient(settings.market_data_url, service="market-data", timeout=10)
    sec_lock = asyncio.Lock()
    state: dict[str, Any] = {"sec": sec, "backfill": None}

    def sec_client() -> SecClient:
        if state["sec"] is None:
            state["sec"] = SecClient(settings.sec_user_agent)
        client: SecClient = state["sec"]
        return client

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt.start()
        with rt.factory() as s, s.begin():
            s.execute(text("UPDATE ingestion_runs SET status='failed', finished_at=now(), "
                           "error='interrupted by service restart' WHERE status='running'"))
        yield
        task = state["backfill"]
        if task is not None:
            task.cancel()
        await market.aclose()
        await rt.stop()

    app = FastAPI(title="fundamentals", version="1.0.0", lifespan=lifespan)
    app.state.rt = rt
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"postgres": rt.db_ready}))

    async def resolve(ticker: str) -> dict[str, Any]:
        r = await market.get(f"/v1/companies/{ticker}")
        if r.status_code == 404:
            raise HTTPException(404, f"unknown ticker {ticker.upper()}")
        r.raise_for_status()
        company: dict[str, Any] = r.json()
        return company

    async def fetch_and_store(company_id: int, ticker: str, cik: int) -> tuple[str, int]:
        async with sec_lock:                         # SEC asks for <= 10 requests/second overall
            try:
                body = await asyncio.to_thread(sec_client().company_facts, cik)
            except Exception as e:  # noqa: BLE001 - recorded, surfaced to the caller as status
                with rt.factory() as s, s.begin():
                    set_status(s, company_id, ticker, cik, "failed", 0, f"{type(e).__name__}: {e}")
                return "failed", 0
        facts = await asyncio.to_thread(parse_company_facts, body) if body else []
        with rt.factory() as s, s.begin():
            n = store_facts(s, company_id, facts)
            set_status(s, company_id, ticker, cik, "ok" if n else "no_data", n, None)
            if n:
                rt.emit(s, "fundamentals.updated", {"company_id": company_id, "ticker": ticker, "facts": n,
                                                    "metrics": sorted({f.metric for f in facts})})
        return ("ok" if n else "no_data"), n

    @app.get("/v1/metrics", tags=["facts"])
    def metric_vocabulary() -> dict[str, dict[str, Any]]:
        """Metric names, units and the XBRL tags they are read from."""
        return {m: {"unit": u, "kind": k, "xbrl_tags": t} for m, (t, u, k) in METRICS.items()}

    @app.get("/v1/companies/{ticker}/facts", response_model=CompanyFacts, tags=["facts"])
    async def company_facts(ticker: str,
                            metrics: Annotated[str | None, Query(description="comma-separated")] = None,
                            refresh: Annotated[str, Query(pattern="^(auto|never|force)$")] = "auto") -> dict[str, Any]:
        """Annual facts. `refresh=auto` fetches from SEC when never fetched or older than the refresh window."""
        c = await resolve(ticker)
        wanted = [m.strip() for m in metrics.split(",")] if metrics else None
        if wanted and (bad := [m for m in wanted if m not in METRICS]):
            raise HTTPException(422, f"unknown metrics {bad}; see /v1/metrics")
        with rt.factory() as s:
            st = get_status(s, c["id"])
        stale = st is None or st["fetched_at"] < datetime.now(UTC) - timedelta(hours=settings.refresh_after_hours)
        if c.get("cik") and (refresh == "force" or (refresh == "auto" and stale)):
            await fetch_and_store(c["id"], c["ticker"], int(c["cik"]))
        with rt.factory() as s:
            st = get_status(s, c["id"])
            facts = read_facts(s, c["id"], wanted)
        return {"ticker": c["ticker"], "company_id": c["id"], "cik": c.get("cik"),
                "fetched_at": st["fetched_at"] if st else None,
                "status": st["status"] if st else ("no_cik" if not c.get("cik") else "not_fetched"),
                "facts": facts}

    async def backfill(run_id: int, limit: int | None, only_missing: bool) -> None:
        done = written = failed = 0
        offset, page = 0, 1000
        try:
            while True:
                r = await market.get("/v1/companies", params={"with_cik": "true", "limit": page, "offset": offset})
                r.raise_for_status()
                companies = r.json()
                if not companies:
                    break
                offset += page
                with rt.factory() as s:
                    have = {row[0] for row in s.execute(text("SELECT company_id FROM fetch_status WHERE status <> 'failed'"))}
                for c in companies:
                    if only_missing and c["id"] in have:
                        continue
                    status, n = await fetch_and_store(c["id"], c["ticker"], int(c["cik"]))
                    done, written, failed = done + 1, written + n, failed + (status == "failed")
                    if done % 25 == 0:
                        with rt.factory() as s, s.begin():
                            s.execute(text("UPDATE ingestion_runs SET rows_written=:w, progress=CAST(:p AS jsonb) "
                                           "WHERE id=:i"), {"w": written, "i": run_id, "p": json.dumps(
                                               {"companies_done": done, "failed": failed, "last": c["ticker"]})})
                    if limit and done >= limit:
                        raise StopAsyncIteration
        except StopAsyncIteration:
            pass
        except Exception as e:
            log.exception("backfill failed")
            with rt.factory() as s, s.begin():
                s.execute(text("UPDATE ingestion_runs SET status='failed', finished_at=now(), error=:e, "
                               "rows_written=:w WHERE id=:i"), {"e": str(e), "w": written, "i": run_id})
            return
        with rt.factory() as s, s.begin():
            s.execute(text("UPDATE ingestion_runs SET status=:st, finished_at=now(), rows_written=:w, "
                           "progress=CAST(:p AS jsonb) WHERE id=:i"),
                      {"st": "ok" if not failed else "partial", "w": written, "i": run_id,
                       "p": json.dumps({"companies_done": done, "failed": failed})})

    @app.post("/v1/jobs/backfill", status_code=202, tags=["ingestion"])
    async def start_backfill(limit: Annotated[int | None, Query(ge=1)] = None, only_missing: bool = True) -> dict[str, Any]:
        """Fetch SEC facts for every NYSE/Nasdaq company with a CIK (about 10 per second)."""
        task = state["backfill"]
        if task is not None and not task.done():
            raise HTTPException(409, "a backfill is already running")
        with rt.factory() as s, s.begin():
            run_id = s.execute(text("INSERT INTO ingestion_runs (job, status) VALUES ('backfill', 'running') "
                                    "RETURNING id")).scalar_one()
        state["backfill"] = asyncio.create_task(backfill(run_id, limit, only_missing))
        return {"run_id": run_id, "started": True}

    @app.get("/v1/jobs", tags=["ingestion"])
    def list_runs(limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[dict[str, Any]]:
        with rt.factory() as s:
            return [dict(r) for r in s.execute(text("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT :l"),
                                               {"l": limit}).mappings()]

    @app.get("/v1/stats", tags=["ingestion"])
    def stats() -> dict[str, Any]:
        with rt.factory() as s:
            return dict(s.execute(text("""
                SELECT (SELECT count(*) FROM fetch_status WHERE status = 'ok') AS companies_with_facts,
                       (SELECT count(*) FROM fetch_status WHERE status = 'no_data') AS companies_without_xbrl,
                       (SELECT count(*) FROM fetch_status WHERE status = 'failed') AS companies_failed,
                       (SELECT count(*) FROM financial_facts) AS facts,
                       (SELECT max(fetched_at) FROM fetch_status) AS last_fetch""")).mappings().one())

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    return create_app()
