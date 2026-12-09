"""DuckDB storage: raw-data cache (prices, fundamentals), computed metrics and analysis views.

Tables
  companies(ticker, name, currency, fundamentals_source)
  company_groups(group_name, ticker)
  prices(ticker, date, adj_close)                 dividend/split-adjusted daily close
  fundamentals(ticker, metric, period_end, value, source)   metric in revenue|net_income|eps_diluted
  fetch_log(ticker, source, fetched_at, status)   drives the cache TTL
  metrics(ticker, metric, years, value, start_date, end_date, computed_at)
Views
  metrics_wide    one row per ticker: tsr_cagr_3y, revenue_cagr_5y, ...
  group_metrics   metrics_wide joined to groups + excess TSR vs the default benchmark
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

log = logging.getLogger(__name__)

METRICS = ["tsr_cagr", "revenue_cagr", "net_income_cagr", "eps_cagr"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    ticker VARCHAR PRIMARY KEY, name VARCHAR, currency VARCHAR, fundamentals_source VARCHAR);
CREATE TABLE IF NOT EXISTS company_groups (
    group_name VARCHAR, ticker VARCHAR, PRIMARY KEY (group_name, ticker));
CREATE TABLE IF NOT EXISTS prices (
    ticker VARCHAR, date DATE, adj_close DOUBLE, PRIMARY KEY (ticker, date));
CREATE TABLE IF NOT EXISTS fundamentals (
    ticker VARCHAR, metric VARCHAR, period_end DATE, value DOUBLE, source VARCHAR,
    PRIMARY KEY (ticker, metric, period_end));
CREATE TABLE IF NOT EXISTS fetch_log (
    ticker VARCHAR, source VARCHAR, fetched_at TIMESTAMP, status VARCHAR,
    PRIMARY KEY (ticker, source));
CREATE TABLE IF NOT EXISTS metrics (
    ticker VARCHAR, metric VARCHAR, years INTEGER, value DOUBLE,
    start_date DATE, end_date DATE, computed_at TIMESTAMP,
    PRIMARY KEY (ticker, metric, years));
"""


def connect(path: Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open the database (creating schema on a writable connection)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if read_only and not path.exists():
        connect(path).close()  # create an empty schema first
    con = duckdb.connect(str(path), read_only=read_only)
    if not read_only:
        con.execute(SCHEMA)
    return con


@contextmanager
def session(path: Path, read_only: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
    """Short-lived connection; DuckDB allows one writer process, so don't hold it open."""
    con = connect(path, read_only=read_only)
    try:
        yield con
    finally:
        con.close()


def safe_query_connection(path: Path) -> duckdb.DuckDBPyConnection:
    """Read-only connection with file/network access disabled, for LLM-written SQL."""
    if not path.exists():
        connect(path).close()
    return duckdb.connect(
        str(path),
        read_only=True,
        config={"enable_external_access": False, "lock_configuration": True},
    )


# ------------------------------------------------------------------ cache bookkeeping
def last_fetch(con: duckdb.DuckDBPyConnection, ticker: str, source: str) -> datetime | None:
    row = con.execute(
        "SELECT fetched_at FROM fetch_log WHERE ticker = ? AND source = ? AND status = 'ok'",
        [ticker, source],
    ).fetchone()
    return row[0] if row else None


def is_stale(con: duckdb.DuckDBPyConnection, ticker: str, source: str, ttl_hours: float) -> bool:
    ts = last_fetch(con, ticker, source)
    if ts is None:
        return True
    age = datetime.now(timezone.utc).replace(tzinfo=None) - ts
    return age.total_seconds() > ttl_hours * 3600


def log_fetch(con: duckdb.DuckDBPyConnection, ticker: str, source: str, status: str = "ok") -> None:
    con.execute(
        "INSERT OR REPLACE INTO fetch_log VALUES (?, ?, ?, ?)",
        [ticker, source, datetime.now(timezone.utc).replace(tzinfo=None), status],
    )


# ------------------------------------------------------------------ writers
def save_prices(con: duckdb.DuckDBPyConnection, ticker: str, s: pd.Series) -> int:
    """Replace a ticker's price history with `s` (date-indexed adjusted closes)."""
    s = s.dropna()
    df = pd.DataFrame({"ticker": ticker, "date": pd.DatetimeIndex(s.index).date, "adj_close": s.to_numpy(dtype=float)})
    con.execute("DELETE FROM prices WHERE ticker = ?", [ticker])
    if not df.empty:
        con.register("_prices_df", df)
        con.execute("INSERT INTO prices SELECT ticker, date, adj_close FROM _prices_df")
        con.unregister("_prices_df")
    return len(df)


def save_fundamentals(con: duckdb.DuckDBPyConnection, ticker: str, series: dict[str, pd.Series], source: str) -> int:
    """Replace a ticker's annual fundamentals."""
    frames = [
        pd.DataFrame({"ticker": ticker, "metric": metric, "period_end": pd.DatetimeIndex(s.index).date,
                      "value": s.to_numpy(dtype=float), "source": source})
        for metric, s in series.items() if not s.dropna().empty
    ]
    con.execute("DELETE FROM fundamentals WHERE ticker = ?", [ticker])
    if not frames:
        return 0
    df = pd.concat(frames, ignore_index=True)
    con.register("_fund_df", df)
    con.execute("INSERT INTO fundamentals SELECT ticker, metric, period_end, value, source FROM _fund_df")
    con.unregister("_fund_df")
    return len(df)


def save_company(con: duckdb.DuckDBPyConnection, ticker: str, name: str | None, currency: str | None,
                 fundamentals_source: str | None) -> None:
    con.execute("INSERT OR REPLACE INTO companies VALUES (?, ?, ?, ?)", [ticker, name, currency, fundamentals_source])


def save_groups(con: duckdb.DuckDBPyConnection, groups: dict[str, list[str]]) -> None:
    """Make company_groups mirror the config file exactly."""
    con.execute("DELETE FROM company_groups")
    rows = [(g, t) for g, tickers in groups.items() for t in tickers]
    if rows:
        con.executemany("INSERT INTO company_groups VALUES (?, ?)", rows)


def save_metrics(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    """Upsert rows with columns ticker, metric, years, value, start_date, end_date."""
    if df.empty:
        return
    df = df.assign(computed_at=datetime.now(timezone.utc).replace(tzinfo=None))
    con.register("_m_df", df)
    con.execute("""INSERT OR REPLACE INTO metrics
                   SELECT ticker, metric, years, value, start_date, end_date, computed_at FROM _m_df""")
    con.unregister("_m_df")


# ------------------------------------------------------------------ readers
def load_prices(con: duckdb.DuckDBPyConnection, ticker: str) -> pd.Series:
    df = con.execute("SELECT date, adj_close FROM prices WHERE ticker = ? ORDER BY date", [ticker]).df()
    return pd.Series(df["adj_close"].to_numpy(), index=pd.DatetimeIndex(df["date"]), dtype=float)


def load_fundamental(con: duckdb.DuckDBPyConnection, ticker: str, metric: str) -> pd.Series:
    df = con.execute(
        "SELECT period_end, value FROM fundamentals WHERE ticker = ? AND metric = ? ORDER BY period_end",
        [ticker, metric],
    ).df()
    return pd.Series(df["value"].to_numpy(), index=pd.DatetimeIndex(df["period_end"]), dtype=float)


# ------------------------------------------------------------------ views
def create_views(con: duckdb.DuckDBPyConnection, years: list[int], benchmark: str) -> None:
    """(Re)build metrics_wide and group_metrics for the configured horizons and benchmark."""
    cols = ",\n  ".join(
        f"max(value) FILTER (WHERE metric = '{m}' AND years = {y}) AS {m}_{y}y"
        for y in years for m in METRICS
    )
    con.execute(f"""
CREATE OR REPLACE VIEW metrics_wide AS
SELECT ticker,
  {cols}
FROM metrics GROUP BY ticker""")
    bench = benchmark.replace("'", "''")
    excess = ",\n  ".join(f"m.tsr_cagr_{y}y - b.tsr_cagr_{y}y AS excess_tsr_{y}y" for y in years)
    con.execute(f"""
CREATE OR REPLACE VIEW group_metrics AS
SELECT g.group_name, m.ticker, c.name, c.currency, m.* EXCLUDE (ticker),
  {excess}
FROM company_groups g
JOIN metrics_wide m USING (ticker)
LEFT JOIN companies c USING (ticker)
LEFT JOIN (SELECT * FROM metrics_wide WHERE ticker = '{bench}') b ON TRUE""")
