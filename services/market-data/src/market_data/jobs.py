"""Ingestion jobs. Each runs in a worker thread, records an `ingestion_runs` row with progress,
and is idempotent (upserts on natural keys), so a re-run or a crash mid-way is safe."""
from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

from market_data import repo
from market_data.providers import ProviderError, sec
from market_data.providers.massive import MassiveClient
from market_data.providers.tiingo import TiingoClient
from market_data.settings import MarketDataSettings
from py_common.runtime import ServiceRuntime

log = logging.getLogger(__name__)

JOBS = ("universe", "daily_prices", "corporate_actions", "history")


class JobRunner:
    def __init__(self, settings: MarketDataSettings, rt: ServiceRuntime,
                 massive: MassiveClient | None = None, tiingo: TiingoClient | None = None,
                 today: Callable[[], date] = lambda: datetime.now(UTC).date()) -> None:
        self.settings, self.rt = settings, rt
        self._massive, self._tiingo = massive, tiingo
        self.today = today
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ingest")

    # providers are created lazily so the API starts without keys (jobs then fail with a clear error)
    @property
    def massive(self) -> MassiveClient:
        if self._massive is None:
            self._massive = MassiveClient(self.settings.massive_api_key.get_secret_value(),
                                          self.settings.massive_base_url, self.settings.massive_min_interval_s)
        return self._massive

    @property
    def tiingo(self) -> TiingoClient:
        if self._tiingo is None:
            self._tiingo = TiingoClient(self.settings.tiingo_api_key.get_secret_value(), self.settings.tiingo_base_url)
        return self._tiingo

    # ------------------------------------------------------------------ orchestration
    def start(self, job: str, params: dict[str, Any]) -> tuple[int, bool]:
        """Start `job` in the background. Returns (run id, started_now); an already running job of the
        same kind is returned instead of starting a second one."""
        if job not in JOBS:
            raise ValueError(f"unknown job {job!r}; expected one of {JOBS}")
        with self.rt.factory() as s, s.begin():
            existing = repo.running_run(s, job)
            if existing is not None:
                return existing, False
            source = {"universe": "sec_edgar", "daily_prices": "massive", "corporate_actions": "massive",
                      "history": "tiingo"}[job]
            run_id = repo.create_run(s, job, source, params)
        self.pool.submit(self._run, job, run_id, params)
        return run_id, True

    def run_sync(self, job: str, params: dict[str, Any]) -> int:
        with self.rt.factory() as s, s.begin():
            run_id = repo.create_run(s, job, "sync", params)
        self._run(job, run_id, params)
        return run_id

    def _run(self, job: str, run_id: int, params: dict[str, Any]) -> None:
        fn = getattr(self, f"job_{job}")
        try:
            rows, status = fn(run_id, **params)
            error = None
        except ProviderError as e:
            rows, status, error = 0, "failed", str(e)
        except Exception as e:
            log.exception("job failed", extra={"job": job, "run_id": run_id})
            rows, status, error = 0, "failed", f"{type(e).__name__}: {e}"
        with self.rt.factory() as s, s.begin():
            if error is None:
                current = repo.get_run(s, run_id)
                rows = max(rows, int(current["rows_written"]) if current else 0)
            repo.finish_run(s, run_id, status, rows, error)
        log.info("job finished", extra={"job": job, "run_id": run_id, "status": status, "rows": rows})

    def _progress(self, run_id: int, rows: int, **progress: Any) -> None:
        with self.rt.factory() as s, s.begin():
            repo.update_run(s, run_id, rows=rows, progress=progress)

    # ------------------------------------------------------------------ jobs
    def job_universe(self, run_id: int) -> tuple[int, str]:
        companies = sec.fetch_universe(self.settings.sec_user_agent)
        if len(companies) < 1000:   # guard against a truncated download wiping the universe
            raise ProviderError(f"SEC list looks truncated ({len(companies)} companies); nothing changed")
        with self.rt.factory() as s, s.begin():
            result = repo.upsert_companies(s, companies)
            repo.upsert_companies(s, repo.BENCHMARKS, deactivate_missing=False)
            seeded = repo.ensure_seed_groups(s)
            self.rt.emit(s, "company.added", {"total": result["total"], "added": result["added"],
                                              "deactivated": result["deactivated"]})
            repo.update_run(s, run_id, progress={**result, "group_members_added": seeded})
        return result["total"], "ok"

    def job_daily_prices(self, run_id: int, days: int | None = None, max_calls: int | None = None) -> tuple[int, str]:
        """Load whole-market daily bars for every missing weekday, newest first, within `days`
        (default: settings.market_history_days). One provider call per day."""
        horizon = days or self.settings.market_history_days
        end = self.today() - timedelta(days=1)             # free plan: previous trading day onwards
        start = end - timedelta(days=horizon)
        with self.rt.factory() as s:
            done = repo.loaded_days(s, "massive", start)
            ids = repo.ticker_ids(s)
        if not ids:
            raise ProviderError("company universe is empty: run the 'universe' job first")
        todo = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        todo = [d for d in reversed(todo) if d.weekday() < 5 and d not in done]
        if max_calls is not None:
            todo = todo[:max_calls]
        total, loaded_days_with_data = 0, []
        for n, day in enumerate(todo, 1):
            bars = self.massive.grouped_daily(day)
            with self.rt.factory() as s, s.begin():
                written = repo.upsert_bars(s, ids, bars, "massive")
                repo.mark_day_loaded(s, "massive", day, written)
            total += written
            if written:
                loaded_days_with_data.append(day)
            self._progress(run_id, total, days_done=n, days_total=len(todo), last_day=day.isoformat())
        if loaded_days_with_data:
            with self.rt.factory() as s, s.begin():
                self.rt.emit(s, "prices.updated", {
                    "source": "massive", "scope": "market",
                    "from": min(loaded_days_with_data).isoformat(), "to": max(loaded_days_with_data).isoformat(),
                    "days": len(loaded_days_with_data), "rows": total})
        return total, "ok"

    def job_corporate_actions(self, run_id: int, days: int | None = None) -> tuple[int, str]:
        since = self.today() - timedelta(days=days or self.settings.market_history_days + 30)
        with self.rt.factory() as s:
            ids = repo.ticker_ids(s)
        divs = self.massive.dividends(since)
        self._progress(run_id, 0, dividends_fetched=len(divs))
        splits = self.massive.splits(since)
        with self.rt.factory() as s, s.begin():
            n = repo.upsert_actions(s, ids, divs, "massive") + repo.upsert_actions(s, ids, splits, "massive")
            repo.update_run(s, run_id, rows=n, progress={"dividends": len(divs), "splits": len(splits)})
        return n, "ok"

    def job_history(self, run_id: int, tickers: list[str] | None = None, years: int | None = None) -> tuple[int, str]:
        """Long split/dividend-adjusted history (Tiingo) for `tickers`, default: every peer-group
        member plus the SPY benchmark. Respects the free plan's monthly distinct-symbol cap."""
        yrs = years or self.settings.long_history_years
        start = self.today().replace(year=self.today().year - yrs) - timedelta(days=10)
        with self.rt.factory() as s:
            ids = repo.ticker_ids(s)
            wanted = [t.upper() for t in tickers] if tickers else [t for _, t in repo.group_member_ids(s)] + ["SPY"]
        total, skipped, failed = 0, [], {}
        for n, t in enumerate(dict.fromkeys(wanted), 1):
            if t not in ids:
                failed[t] = "not in company universe"
                continue
            with self.rt.factory() as s, s.begin():
                allowed = repo.claim_symbol(s, "tiingo", t, self.settings.tiingo_monthly_symbol_cap,
                                            datetime.now(UTC))
            if not allowed:
                skipped.append(t)
                continue
            try:
                bars, actions = self.tiingo.history(t, start)
            except ProviderError as e:
                failed[t] = str(e)
                continue
            with self.rt.factory() as s, s.begin():
                total += repo.upsert_bars(s, ids, bars, "tiingo")
                repo.upsert_actions(s, ids, actions, "tiingo")
                self.rt.emit(s, "prices.updated", {"source": "tiingo", "scope": "ticker", "ticker": t,
                                                   "company_id": ids[t], "rows": len(bars)})
            self._progress(run_id, total, tickers_done=n, tickers_total=len(wanted), last=t,
                           over_monthly_cap=skipped, failed=failed)
        status = "ok" if not failed and not skipped else ("partial" if total else "failed")
        return total, status
