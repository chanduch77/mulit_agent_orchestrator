"""
market_data_apis.py - free data sources for company CAGR and shareholder-return (TSR) dashboards.

Sources
  1. SEC EDGAR (data.sec.gov)  - fundamentals for US companies. NO key needed (just a User-Agent with your email).
  2. yfinance (Yahoo Finance)  - adjusted prices incl. dividends -> TSR. NO key needed. Global tickers (e.g. TCS.NS).
  3. Financial Modeling Prep   - ready-made statements & growth. Free key: 250 calls/day.
  4. FRED (St. Louis Fed)      - benchmarks: S&P 500 index, rates, CPI. Free key.

Setup
  pip install yfinance pandas requests
  export SEC_USER_AGENT="Your Name your.email@example.com"
  export FMP_API_KEY="..."     # https://site.financialmodelingprep.com/developer/docs  (sign up -> dashboard)
  export FRED_API_KEY="..."    # https://fred.stlouisfed.org/docs/api/api_key.html

Run
  python market_data_apis.py AAPL MSFT NVDA --years 5
"""
from __future__ import annotations

import argparse
import os
import time
from functools import lru_cache

import pandas as pd
import requests

try:  # pick up SEC_USER_AGENT / API keys from a local .env before reading them below
    from dotenv import load_dotenv

    from pathlib import Path

    load_dotenv()  # prototype/.env (if any) wins
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")  # then the repo-root .env
except ImportError:
    pass

SEC_UA = os.getenv("SEC_USER_AGENT", "CAGR Dashboard Project contact@example.com")
FMP_KEY = os.getenv("FMP_API_KEY")
FRED_KEY = os.getenv("FRED_API_KEY")


# ---------------------------------------------------------------- metrics
def cagr(start: float, end: float, years: float) -> float | None:
    """Compound annual growth rate. None if undefined (non-positive start/end or zero years)."""
    if start is None or end is None or years <= 0 or start <= 0 or end <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def cagr_window(s: pd.Series, years: int, tolerance_days: int = 31) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """(start_date, end_date) used for a `years` CAGR on `s`, or None if history is too short.

    The start point is the observation *nearest* to (last date - years), within `tolerance_days`
    either side. Fiscal years on a 52/53-week calendar drift by a few days (AAPL: 2021-09-25 vs
    2026-09-26), so a strict ">= cutoff" would skip the right year and wrongly return None.
    """
    s = s.dropna().sort_index()
    if len(s) < 2:
        return None
    end_date = s.index[-1]
    target = end_date - pd.DateOffset(years=years)
    start_date = s.index[s.index.get_indexer([target], method="nearest")[0]]
    if abs(start_date - target) > pd.Timedelta(days=tolerance_days) or start_date >= end_date:
        return None  # not enough history
    return start_date, end_date


def series_cagr(s: pd.Series, years: int) -> float | None:
    """CAGR over the last `years` of a date-indexed series."""
    s = s.dropna().sort_index()
    window = cagr_window(s, years)
    if window is None:
        return None
    start_date, end_date = window
    actual_years = (end_date - start_date).days / 365.25
    return cagr(float(s.loc[start_date]), float(s.loc[end_date]), actual_years)


# ---------------------------------------------------------------- 1. SEC EDGAR
_SEC_HEADERS = {"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}


@lru_cache(maxsize=1)
def sec_ticker_map() -> dict[str, int]:
    """Ticker -> CIK for every SEC registrant."""
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=_SEC_HEADERS, timeout=30)
    r.raise_for_status()
    return {v["ticker"].upper(): int(v["cik_str"]) for v in r.json().values()}


def sec_company_facts(ticker: str) -> dict:
    cik = sec_ticker_map()[ticker.upper()]
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    r = requests.get(url, headers=_SEC_HEADERS, timeout=30)
    r.raise_for_status()
    time.sleep(0.12)  # SEC asks for <= 10 requests/second
    return r.json()


REVENUE_TAGS = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "RevenuesNetOfInterestExpense",  # banks (GS, WFC)
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
]


def sec_annual_frame(facts: dict, tags: list[str], unit: str = "USD") -> pd.DataFrame:
    """Annual (10-K, full-year) values merged across `tags`: columns end, val, filed, tag.

    Companies switch XBRL tags over time (NVDA moved from RevenueFromContractWith... to
    Revenues in 2022), so every tag is read and merged. For each period end the most recently
    filed value wins (restatements); within one filing, the earlier tag in `tags` wins.
    """
    gaap = facts.get("facts", {}).get("us-gaap", {})
    rows = []
    for rank, tag in enumerate(tags):
        for f in gaap.get(tag, {}).get("units", {}).get(unit, []):
            if f.get("form") != "10-K" or f.get("fp") != "FY" or "start" not in f:
                continue
            days = (pd.Timestamp(f["end"]) - pd.Timestamp(f["start"])).days
            if 350 <= days <= 380:  # full fiscal year only
                rows.append((pd.Timestamp(f["end"]), f["val"], pd.Timestamp(f["filed"]), tag, rank))
    if not rows:
        return pd.DataFrame(columns=["end", "val", "filed", "tag"])
    df = pd.DataFrame(rows, columns=["end", "val", "filed", "tag", "rank"])
    df = df.sort_values(["filed", "rank"], ascending=[True, False])
    df = df.drop_duplicates("end", keep="last").sort_values("end")
    return df.drop(columns="rank").reset_index(drop=True)


def sec_annual_series(facts: dict, tags: list[str], unit: str = "USD") -> pd.Series:
    """Annual (10-K, full-year) values merged across `tags`, indexed by period end."""
    df = sec_annual_frame(facts, tags, unit)
    if df.empty:
        return pd.Series(dtype=float)
    return df.set_index("end")["val"].astype(float).rename(None)


def split_adjust(df: pd.DataFrame, splits: pd.Series) -> pd.Series:
    """Restate per-share values to today's share count.

    Each value is on the share basis in force when it was `filed`; divide by every split ratio
    dated after that filing. Without this NVDA's diluted EPS jumps 3.85 -> 0.17 across its
    2024 10:1 split and the EPS CAGR is wrong.
    """
    if df.empty:
        return pd.Series(dtype=float)
    splits = splits[splits > 0] if splits is not None else pd.Series(dtype=float)
    idx = pd.DatetimeIndex(splits.index)
    splits = pd.Series(splits.to_numpy(dtype=float), index=idx.tz_localize(None) if idx.tz else idx)

    def factor(filed: pd.Timestamp) -> float:
        later = splits[splits.index > filed]
        return float(later.prod()) if not later.empty else 1.0

    vals = [v / factor(f) for v, f in zip(df["val"], df["filed"], strict=True)]
    return pd.Series(vals, index=pd.DatetimeIndex(df["end"]), dtype=float)


def stock_splits(ticker: str) -> pd.Series:
    """Split history from yfinance (date -> ratio, e.g. 10.0 for 10:1)."""
    import yfinance as yf

    try:
        return yf.Ticker(ticker).splits
    except Exception:  # noqa: BLE001 - splits are a best-effort correction
        return pd.Series(dtype=float)


def sec_fundamentals(ticker: str, splits: pd.Series | None = None) -> dict[str, pd.Series]:
    """Annual revenue, net income and split-adjusted diluted EPS from SEC company facts."""
    facts = sec_company_facts(ticker)
    if splits is None:
        splits = stock_splits(ticker)
    eps = sec_annual_frame(facts, ["EarningsPerShareDiluted"], unit="USD/shares")
    return {
        "revenue": sec_annual_series(facts, REVENUE_TAGS),
        "net_income": sec_annual_series(facts, ["NetIncomeLoss"]),
        "eps_diluted": split_adjust(eps, splits),
    }


def yf_fundamentals(ticker: str) -> dict[str, pd.Series]:
    """Fallback for non-SEC tickers (e.g. TCS.NS): yfinance annual statements.

    Yahoo only returns the last ~4 fiscal years, so these support 3-year CAGRs at most.
    Values are in the company's reporting currency.
    """
    import yfinance as yf

    stmt = yf.Ticker(ticker).income_stmt

    def first_row(candidates: list[str]) -> pd.Series:
        for row in candidates:
            if stmt is not None and not stmt.empty and row in stmt.index:
                s = pd.to_numeric(stmt.loc[row], errors="coerce").dropna()
                if not s.empty:
                    s.index = pd.DatetimeIndex(s.index)
                    return s.sort_index().astype(float)
        return pd.Series(dtype=float)

    revenue = first_row(["Total Revenue", "Operating Revenue"])
    net_income = first_row(["Net Income", "Net Income Common Stockholders"])
    eps = first_row(["Diluted EPS", "Basic EPS"])
    if eps.empty:  # some Indian listings omit EPS rows: derive from net income / shares
        shares = first_row(["Diluted Average Shares", "Basic Average Shares"])
        if not shares.empty:
            eps = (net_income / shares).dropna()
    return {"revenue": revenue, "net_income": net_income, "eps_diluted": eps}


# ---------------------------------------------------------------- 2. yfinance
def adjusted_prices(tickers: list[str], period: str = "max") -> pd.DataFrame:
    """Dividend- and split-adjusted closes (auto_adjust=True) -> total-return price series."""
    import yfinance as yf

    df = yf.download(tickers, period=period, auto_adjust=True, progress=False)["Close"]
    if isinstance(df, pd.Series):
        df = df.to_frame(tickers[0])
    return df


# ---------------------------------------------------------------- 3. Financial Modeling Prep
def fmp(endpoint: str, **params) -> list | dict:
    """Generic FMP call, e.g. fmp('income-statement', symbol='AAPL', period='annual', limit=5)."""
    if not FMP_KEY:
        raise RuntimeError("Set FMP_API_KEY")
    r = requests.get(f"https://financialmodelingprep.com/stable/{endpoint}",
                     params={**params, "apikey": FMP_KEY}, timeout=30)
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- 4. FRED
def fred_series(series_id: str = "SP500") -> pd.Series:
    """FRED series, e.g. SP500 (index level), CPIAUCSL (CPI), DGS10 (10y Treasury)."""
    if not FRED_KEY:
        raise RuntimeError("Set FRED_API_KEY")
    r = requests.get("https://api.stlouisfed.org/fred/series/observations",
                     params={"series_id": series_id, "api_key": FRED_KEY, "file_type": "json"}, timeout=30)
    r.raise_for_status()
    obs = pd.DataFrame(r.json()["observations"])
    return pd.to_numeric(obs["value"], errors="coerce").set_axis(pd.to_datetime(obs["date"])).dropna()


# ---------------------------------------------------------------- summary table
def summary(tickers: list[str], years: int = 5) -> pd.DataFrame:
    prices = adjusted_prices(tickers)
    rows = []
    for t in tickers:
        row = {"ticker": t, f"tsr_cagr_{years}y": series_cagr(prices[t], years)}
        try:
            f = sec_fundamentals(t)
        except (KeyError, requests.HTTPError):
            f = yf_fundamentals(t)  # non-US ticker or not in EDGAR -> Yahoo statements (~4 years)
        row[f"revenue_cagr_{years}y"] = series_cagr(f["revenue"], years)
        row[f"net_income_cagr_{years}y"] = series_cagr(f["net_income"], years)
        row[f"eps_cagr_{years}y"] = series_cagr(f["eps_diluted"], years)
        rows.append(row)
    return pd.DataFrame(rows).set_index("ticker")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--years", type=int, default=5)
    a = ap.parse_args()
    out = summary(a.tickers, a.years)
    pd.set_option("display.float_format", "{:.1%}".format)
    print(out)
    out.to_csv("cagr_summary.csv")
    print("\nSaved cagr_summary.csv")
