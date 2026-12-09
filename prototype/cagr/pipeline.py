"""Fetch data into the DuckDB cache (only when stale) and compute 3/5/10-year metrics."""
from __future__ import annotations

import logging
import os

import pandas as pd
import requests

import market_data_apis as mda
from cagr import db
from cagr.config import AppConfig

log = logging.getLogger(__name__)

FRED_PREFIX = "FRED:"


def _is_us_sec(ticker: str) -> bool:
    try:
        return ticker.upper() in mda.sec_ticker_map()
    except requests.RequestException as e:
        log.warning("SEC ticker map unavailable (%s); using Yahoo fundamentals", e)
        return False


def _company_info(ticker: str) -> tuple[str | None, str | None]:
    import yfinance as yf

    try:
        info = yf.Ticker(ticker).info or {}
        return info.get("shortName") or info.get("longName"), info.get("currency")
    except Exception:  # noqa: BLE001 - names are cosmetic
        return None, None


def refresh_prices(con, tickers: list[str], ttl_hours: float, force: bool = False) -> list[str]:
    """Download adjusted prices for stale tickers in one batch. Returns tickers refreshed."""
    yahoo = [t for t in tickers if not t.startswith(FRED_PREFIX)]
    stale = [t for t in yahoo if force or db.is_stale(con, t, "prices", ttl_hours)]
    if stale:
        log.info("downloading prices for %s", stale)
        prices = mda.adjusted_prices(stale)
        for t in stale:
            s = prices[t] if t in prices else pd.Series(dtype=float)
            n = db.save_prices(con, t, s)
            db.log_fetch(con, t, "prices", "ok" if n else "empty")
            if not n:
                log.warning("no prices returned for %s", t)
    for t in [t for t in tickers if t.startswith(FRED_PREFIX)]:
        if force or db.is_stale(con, t, "prices", ttl_hours):
            s = mda.fred_series(t.removeprefix(FRED_PREFIX))
            db.save_prices(con, t, s)
            db.log_fetch(con, t, "prices")
            stale.append(t)
    return stale


def refresh_fundamentals(con, tickers: list[str], ttl_hours: float, force: bool = False) -> list[str]:
    """SEC EDGAR for US filers, Yahoo statements otherwise. Returns tickers refreshed."""
    done = []
    for t in tickers:
        if not (force or db.is_stale(con, t, "fundamentals", ttl_hours)):
            continue
        name, currency = _company_info(t)
        source = "sec" if _is_us_sec(t) else "yahoo"
        try:
            series = mda.sec_fundamentals(t) if source == "sec" else mda.yf_fundamentals(t)
        except (requests.RequestException, KeyError, ValueError) as e:
            log.warning("fundamentals failed for %s: %s", t, e)
            db.log_fetch(con, t, "fundamentals", "error")
            continue
        n = db.save_fundamentals(con, t, series, source)
        db.save_company(con, t, name, currency, source)
        db.log_fetch(con, t, "fundamentals", "ok" if n else "empty")
        log.info("fundamentals %s: %d rows from %s", t, n, source)
        done.append(t)
    return done


def compute_metrics(con, tickers: list[str], years: list[int]) -> pd.DataFrame:
    """CAGR metrics from cached data only (no network). Stored in `metrics`."""
    rows = []
    sources = {"tsr_cagr": None, "revenue_cagr": "revenue", "net_income_cagr": "net_income", "eps_cagr": "eps_diluted"}
    for t in tickers:
        for metric, fund in sources.items():
            s = db.load_prices(con, t) if fund is None else db.load_fundamental(con, t, fund)
            for y in years:
                window = mda.cagr_window(s, y)
                value = mda.series_cagr(s, y)
                rows.append({
                    "ticker": t, "metric": metric, "years": y, "value": value,
                    "start_date": window[0].date() if window else None,
                    "end_date": window[1].date() if window else None,
                })
    df = pd.DataFrame(rows)
    db.save_metrics(con, df)
    return df


def benchmark_tickers(cfg: AppConfig) -> list[str]:
    out = list(cfg.settings.benchmarks)
    if os.getenv("FRED_API_KEY") and f"{FRED_PREFIX}SP500" not in out:
        out.append(f"{FRED_PREFIX}SP500")
    return out


def refresh(cfg: AppConfig, groups: list[str] | None = None, force: bool = False) -> dict[str, list[str]]:
    """Refresh stale data for the selected groups (all by default) + benchmarks, recompute metrics."""
    selected = [cfg.group(g) for g in groups] if groups else cfg.groups
    companies: list[str] = []
    for g in selected:
        companies += [t for t in g.tickers if t not in companies]
    benches = benchmark_tickers(cfg)
    ttl = cfg.settings.cache_ttl_hours
    with db.session(cfg.db_file) as con:
        db.save_groups(con, {g.name: g.tickers for g in cfg.groups})
        priced = refresh_prices(con, companies + benches, ttl.prices, force)
        funded = refresh_fundamentals(con, companies, ttl.fundamentals, force)
        for b in benches:
            db.save_company(con, b, b, None, None)
        compute_metrics(con, companies + benches, cfg.settings.cagr_years)
        db.create_views(con, cfg.settings.cagr_years, cfg.settings.default_benchmark)
    return {"prices": priced, "fundamentals": funded}
