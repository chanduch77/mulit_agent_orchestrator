"""ingestion-worker: runs the refresh plan once at start-up and then every day at RUN_AT_UTC.
It owns no data: it only calls the market-data and fundamentals APIs (spec: services own their data).

Plan, in order:
  1. universe           SEC list of every NYSE + Nasdaq company (+ seed peer groups)
  2. fundamentals       SEC facts for every company not fetched yet (~10 companies/second, runs in parallel)
  3. corporate_actions  dividends + splits for the whole market
  4. history            10-year adjusted prices (Tiingo) for peer-group members + SPY
  5. daily_prices       whole-market daily bars, newest first, back-filling missing days (~5 days/minute)
"""
from __future__ import annotations

import asyncio
import logging
import signal
from datetime import UTC, datetime, time, timedelta
from typing import Any

from pydantic import Field

from py_common.http import ServiceClient
from py_common.logging import configure_logging
from py_common.settings import ServiceSettings

log = logging.getLogger("ingestion-worker")


class WorkerSettings(ServiceSettings):
    service_name: str = "ingestion-worker"
    market_data_url: str = "http://market-data:8001"
    fundamentals_url: str = "http://fundamentals:8002"
    run_at_utc: time = time(22, 30)                  # after the US close; previous-day data is complete
    run_on_start: bool = True
    fundamentals_backfill: bool = True
    poll_s: float = Field(default=10, gt=0)


async def wait_ready(client: ServiceClient, name: str, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            if (await client.get("/readyz")).status_code == 200:
                return
        except Exception as e:  # noqa: BLE001 - not up yet
            log.debug("not ready", extra={"downstream": name, "error": str(e)})
        log.info("waiting for service", extra={"downstream": name})
        await asyncio.sleep(3)


async def run_job(market: ServiceClient, job: str, params: dict[str, Any], poll_s: float, stop: asyncio.Event) -> str:
    r = await market.post(f"/v1/jobs/{job}", json={"params": params})
    r.raise_for_status()
    run_id = r.json()["run_id"]
    log.info("job started", extra={"job": job, "run_id": run_id})
    while not stop.is_set():
        run = (await market.get(f"/v1/jobs/{run_id}")).json()
        if run["status"] != "running":
            log.info("job finished", extra={"job": job, "run_id": run_id, "status": run["status"],
                                            "rows": run["rows_written"], "error": run.get("error")})
            return str(run["status"])
        await asyncio.sleep(poll_s)
    return "stopped"


async def refresh(settings: WorkerSettings, market: ServiceClient, fundamentals: ServiceClient,
                  stop: asyncio.Event) -> None:
    """The universe goes first (everything keys on it). The SEC fundamentals backfill then runs in the
    fundamentals service in parallel with the price jobs, since they use different providers."""
    try:
        if await run_job(market, "universe", {}, settings.poll_s, stop) != "ok":
            log.error("universe refresh failed; skipping the rest of this run")
            return
    except Exception:
        log.exception("universe refresh could not run")
        return
    if settings.fundamentals_backfill:
        try:
            r = await fundamentals.post("/v1/jobs/backfill", params={"only_missing": "true"})
            log.info("fundamentals backfill requested", extra={"status": r.status_code, "body": r.text[:200]})
        except Exception:
            log.exception("fundamentals backfill could not start")
    for job in ("corporate_actions", "history", "daily_prices"):
        if stop.is_set():
            return
        try:
            await run_job(market, job, {}, settings.poll_s, stop)
        except Exception:
            log.exception("job could not run", extra={"job": job})


def seconds_until(t: time, now: datetime) -> float:
    target = datetime.combine(now.date(), t, tzinfo=UTC)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def amain() -> None:
    settings = WorkerSettings()
    configure_logging(settings.service_name, settings.log_level)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    market = ServiceClient(settings.market_data_url, service="market-data", timeout=30)
    fundamentals = ServiceClient(settings.fundamentals_url, service="fundamentals", timeout=30)
    await wait_ready(market, "market-data", stop)
    await wait_ready(fundamentals, "fundamentals", stop)
    if settings.run_on_start:
        await refresh(settings, market, fundamentals, stop)
    while not stop.is_set():
        delay = seconds_until(settings.run_at_utc, datetime.now(UTC))
        log.info("next refresh scheduled", extra={"in_s": round(delay)})
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            await refresh(settings, market, fundamentals, stop)
    await market.aclose()
    await fundamentals.aclose()


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
