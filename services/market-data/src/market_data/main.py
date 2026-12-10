"""market-data service: company universe (every NYSE + Nasdaq listing), daily prices, corporate
actions, peer groups and ingestion jobs. Owns schema `market`."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from market_data import repo
from market_data.jobs import JOBS, JobRunner
from market_data.settings import MarketDataSettings
from py_common.correlation import CorrelationIdMiddleware
from py_common.health import health_router
from py_common.logging import configure_logging
from py_common.runtime import ServiceRuntime
from py_common.telemetry import setup_telemetry

log = logging.getLogger("market-data")
_PKG = Path(__file__).resolve().parent
# installed wheel: packaged copy; source checkout: services/market-data/migrations
MIGRATIONS = _PKG / "_migrations" if (_PKG / "_migrations").is_dir() else _PKG.parents[1] / "migrations"


class Company(BaseModel):
    id: int
    ticker: str
    exchange: str
    name: str
    cik: int | None = None
    country: str | None = None
    sector: str | None = None
    industry: str | None = None
    currency: str
    fiscal_year_end_month: int | None = None
    is_active: bool


class PricePoint(BaseModel):
    date: date
    close: float
    adj_close: float = Field(description="split + dividend adjusted close (for total return)")


class Prices(BaseModel):
    ticker: str
    company_id: int
    source: str | None
    rows: list[PricePoint]


class Action(BaseModel):
    action_date: date
    action_type: str
    value: float
    source: str


class PeerGroup(BaseModel):
    name: str
    description: str | None = None
    tickers: list[str]


class PeerGroupIn(BaseModel):
    description: str | None = None
    tickers: list[str] = Field(min_length=1, max_length=200)


class PeerGroupOut(PeerGroup):
    unknown_tickers: list[str] = []


class JobIn(BaseModel):
    params: dict[str, Any] = {}


class JobStarted(BaseModel):
    run_id: int
    started: bool


def create_app(settings: MarketDataSettings | None = None, runner: JobRunner | None = None) -> FastAPI:
    settings = settings or MarketDataSettings()
    configure_logging(settings.service_name, settings.log_level)
    rt = ServiceRuntime(settings, MIGRATIONS)
    jobs = runner or JobRunner(settings, rt)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt.start()
        with rt.factory() as s, s.begin():
            n = repo.fail_interrupted_runs(s)
        if n:
            log.warning("marked interrupted ingestion runs as failed", extra={"runs": n})
        yield
        jobs.pool.shutdown(wait=False, cancel_futures=True)
        await rt.stop()

    app = FastAPI(title="market-data", version="1.0.0", lifespan=lifespan)
    app.state.rt, app.state.jobs = rt, jobs
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"postgres": rt.db_ready}))

    def company_or_404(ticker: str) -> dict[str, Any]:
        with rt.factory() as s:
            c = repo.get_company(s, ticker)
        if c is None:
            raise HTTPException(404, f"unknown ticker {ticker.upper()}")
        return c

    @app.get("/v1/companies", response_model=list[Company], tags=["companies"])
    def list_companies(q: Annotated[str | None, Query(max_length=100)] = None,
                       exchange: Annotated[str | None, Query(pattern="^(NYSE|NASDAQ|nyse|nasdaq)$")] = None,
                       with_cik: bool = False,
                       limit: Annotated[int, Query(ge=1, le=5000)] = 50,
                       offset: Annotated[int, Query(ge=0)] = 0) -> list[dict[str, Any]]:
        """Search by ticker (exact/prefix) or company name; or page through the whole universe."""
        with rt.factory() as s:
            return repo.search_companies(s, q, exchange, limit, offset, with_cik)

    @app.get("/v1/companies/{ticker}", response_model=Company, tags=["companies"])
    def get_company(ticker: str) -> dict[str, Any]:
        return company_or_404(ticker)

    @app.get("/v1/company-ids/{company_id}", response_model=Company, tags=["companies"])
    def get_company_by_id(company_id: int) -> dict[str, Any]:
        with rt.factory() as s:
            c = repo.get_company_by_id(s, company_id)
        if c is None:
            raise HTTPException(404, "unknown company id")
        return c

    @app.get("/v1/companies/{ticker}/prices", response_model=Prices, tags=["prices"])
    def get_prices(ticker: str, start: date | None = None, end: date | None = None) -> dict[str, Any]:
        c = company_or_404(ticker)
        with rt.factory() as s:
            p = repo.prices(s, c["id"], start, end)
        return {"ticker": c["ticker"], "company_id": c["id"], **p}

    @app.post("/v1/companies/{ticker}/prices:refresh", response_model=JobStarted, tags=["prices"])
    def refresh_history(ticker: str) -> JobStarted:
        """Fetch long (10-year) adjusted history for one ticker from the long-history provider."""
        c = company_or_404(ticker)
        run_id, started = jobs.start("history", {"tickers": [c["ticker"]]})
        return JobStarted(run_id=run_id, started=started)

    @app.get("/v1/companies/{ticker}/corporate-actions", response_model=list[Action], tags=["prices"])
    def get_actions(ticker: str, since: date | None = None) -> list[dict[str, Any]]:
        c = company_or_404(ticker)
        with rt.factory() as s:
            return repo.corporate_actions(s, c["id"], since)

    @app.get("/v1/peer-groups", response_model=list[PeerGroup], tags=["peer groups"])
    def list_groups() -> list[dict[str, Any]]:
        with rt.factory() as s:
            return repo.list_groups(s)

    @app.get("/v1/peer-groups/{name}", response_model=PeerGroup, tags=["peer groups"])
    def get_group(name: str) -> dict[str, Any]:
        with rt.factory() as s:
            g = repo.get_group(s, name)
        if g is None:
            raise HTTPException(404, f"unknown peer group {name!r}")
        return g

    @app.put("/v1/peer-groups/{name}", response_model=PeerGroupOut, tags=["peer groups"])
    def put_group(name: str, body: PeerGroupIn) -> dict[str, Any]:
        with rt.factory() as s, s.begin():
            g, unknown = repo.put_group(s, name, body.description, body.tickers)
        return {**g, "unknown_tickers": unknown}

    @app.post("/v1/jobs/{job}", response_model=JobStarted, status_code=202, tags=["ingestion"])
    def start_job(job: str, body: JobIn | None = None) -> JobStarted:
        """Jobs: universe (SEC list of NYSE+Nasdaq companies), daily_prices (whole market, one call
        per day), corporate_actions (dividends + splits), history (10-year adjusted prices)."""
        if job not in JOBS:
            raise HTTPException(404, f"unknown job; expected one of {list(JOBS)}")
        run_id, started = jobs.start(job, (body.params if body else {}))
        return JobStarted(run_id=run_id, started=started)

    @app.get("/v1/jobs", tags=["ingestion"])
    def list_runs(limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[dict[str, Any]]:
        with rt.factory() as s:
            return repo.list_runs(s, limit)

    @app.get("/v1/jobs/{run_id}", tags=["ingestion"])
    def get_run(run_id: int) -> dict[str, Any]:
        with rt.factory() as s:
            r = repo.get_run(s, run_id)
        if r is None:
            raise HTTPException(404, "unknown run")
        return r

    @app.get("/v1/stats", tags=["ingestion"])
    def get_stats() -> dict[str, Any]:
        with rt.factory() as s:
            return repo.stats(s)

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    return create_app()
