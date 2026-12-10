"""SQL for the market schema (search_path is pinned to it; no other schema is reachable)."""
from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from market_data.adjust import adjust_closes
from market_data.providers import Bar, CorporateAction, ListedCompany

BENCHMARKS = [ListedCompany(ticker="SPY", name="SPDR S&P 500 ETF Trust (benchmark)", cik=0, exchange="NYSEARCA")]

SEED_GROUPS: dict[str, tuple[str, list[str]]] = {
    "US Big Tech": ("Mega-cap US technology platforms", ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META"]),
    "US Banks": ("Largest US banks by assets", ["JPM", "BAC", "WFC", "C", "GS", "MS"]),
    "US Fashion & Luxury": ("Tapestry (Coach, Kate Spade) and US-listed fashion/luxury peers",
                            ["TPR", "CPRI", "RL", "PVH"]),
}

COMPANY_COLS = ("id, ticker, exchange, name, cik, country, sector, industry, currency, "
                "fiscal_year_end_month, is_active")


# ------------------------------------------------------------------ companies
def upsert_companies(s: Session, companies: Sequence[ListedCompany], deactivate_missing: bool = True) -> dict[str, int]:
    before = s.execute(text("SELECT count(*) FROM companies")).scalar_one()
    rows = [{"ticker": c.ticker, "exchange": c.exchange, "name": c.name, "cik": c.cik or None} for c in companies]
    for i in range(0, len(rows), 2000):
        s.execute(text("""
            INSERT INTO companies (ticker, exchange, name, cik, country, currency)
            VALUES (:ticker, :exchange, :name, :cik, 'US', 'USD')
            ON CONFLICT (ticker, exchange) DO UPDATE
              SET name = EXCLUDED.name, cik = COALESCE(EXCLUDED.cik, companies.cik),
                  is_active = TRUE, updated_at = now()
              WHERE companies.name IS DISTINCT FROM EXCLUDED.name
                 OR companies.cik IS DISTINCT FROM EXCLUDED.cik OR NOT companies.is_active"""), rows[i:i + 2000])
    after = s.execute(text("SELECT count(*) FROM companies")).scalar_one()
    deactivated = 0
    if deactivate_missing and companies:
        keys = [f"{c.ticker}|{c.exchange}" for c in companies]
        deactivated = s.execute(text("""
            UPDATE companies SET is_active = FALSE, updated_at = now()
            WHERE is_active AND exchange IN ('NYSE','NASDAQ') AND NOT (ticker || '|' || exchange = ANY(:keys))"""),
            {"keys": keys}).rowcount  # type: ignore[attr-defined]
    return {"total": len(rows), "added": int(after - before), "deactivated": int(deactivated or 0)}


def ticker_ids(s: Session) -> dict[str, int]:
    """Active ticker -> company id (an active ticker is unique across NYSE/NASDAQ)."""
    return {r.ticker: r.id for r in s.execute(text(
        "SELECT DISTINCT ON (ticker) ticker, id FROM companies WHERE is_active ORDER BY ticker, id"))}


def get_company(s: Session, ticker: str) -> dict[str, Any] | None:
    row = s.execute(text(f"SELECT {COMPANY_COLS} FROM companies WHERE ticker = :t "  # noqa: S608 - constant cols
                         "ORDER BY is_active DESC, id LIMIT 1"), {"t": ticker.upper()}).mappings().first()
    return dict(row) if row else None


def get_company_by_id(s: Session, company_id: int) -> dict[str, Any] | None:
    row = s.execute(text(f"SELECT {COMPANY_COLS} FROM companies WHERE id = :i"),  # noqa: S608
                    {"i": company_id}).mappings().first()
    return dict(row) if row else None


def search_companies(s: Session, q: str | None, exchange: str | None, limit: int, offset: int,
                     with_cik: bool = False) -> list[dict[str, Any]]:
    where = ["is_active"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if q:
        where.append("(ticker = upper(:q) OR ticker LIKE upper(:q) || '%' OR lower(name) LIKE '%' || lower(:q) || '%')")
        params["q"] = q.strip()
    if exchange:
        where.append("exchange = :ex")
        params["ex"] = exchange.upper()
    if with_cik:
        where.append("cik IS NOT NULL")
    order = ("CASE WHEN ticker = upper(:q) THEN 0 WHEN ticker LIKE upper(:q) || '%' THEN 1 ELSE 2 END, "
             if q else "")
    sql = (f"SELECT {COMPANY_COLS} FROM companies WHERE {' AND '.join(where)} "  # noqa: S608 - fixed fragments
           f"ORDER BY {order}length(ticker), ticker LIMIT :limit OFFSET :offset")
    return [dict(r) for r in s.execute(text(sql), params).mappings()]


def stats(s: Session) -> dict[str, Any]:
    row = s.execute(text("""
        SELECT (SELECT count(*) FROM companies WHERE is_active) AS companies,
               (SELECT count(*) FROM companies WHERE is_active AND exchange = 'NYSE') AS nyse,
               (SELECT count(*) FROM companies WHERE is_active AND exchange = 'NASDAQ') AS nasdaq,
               (SELECT count(*) FROM daily_prices) AS price_rows,
               (SELECT count(DISTINCT company_id) FROM daily_prices) AS companies_with_prices,
               (SELECT min(trade_date) FROM daily_prices WHERE source = 'massive') AS market_first_day,
               (SELECT max(trade_date) FROM daily_prices) AS last_trade_date,
               (SELECT count(*) FROM market_days_loaded WHERE source = 'massive' AND rows > 0) AS market_days,
               (SELECT count(DISTINCT company_id) FROM daily_prices WHERE source = 'tiingo') AS long_history_companies,
               (SELECT count(*) FROM corporate_actions) AS corporate_actions""")).mappings().one()
    return dict(row)


# ------------------------------------------------------------------ prices
def upsert_bars(s: Session, ids: dict[str, int], bars: Iterable[Bar], source: str) -> int:
    rows = [{"cid": ids[b.ticker], "d": b.trade_date, "o": b.open, "h": b.high, "l": b.low, "c": b.close,
             "a": b.adj_close, "v": b.volume, "src": source} for b in bars if b.ticker in ids]
    for i in range(0, len(rows), 5000):
        s.execute(text("""
            INSERT INTO daily_prices (company_id, trade_date, open, high, low, close, adj_close, volume, source)
            VALUES (:cid, :d, :o, :h, :l, :c, :a, :v, :src)
            ON CONFLICT (company_id, trade_date, source) DO UPDATE
              SET open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low, close = EXCLUDED.close,
                  adj_close = EXCLUDED.adj_close, volume = EXCLUDED.volume, ingested_at = now()"""), rows[i:i + 5000])
    return len(rows)


def upsert_actions(s: Session, ids: dict[str, int], actions: Iterable[CorporateAction], source: str) -> int:
    rows = [{"cid": ids[a.ticker], "d": a.action_date, "t": a.action_type, "v": a.value, "src": source}
            for a in actions if a.ticker in ids]
    if rows:
        s.execute(text("""
            INSERT INTO corporate_actions (company_id, action_date, action_type, value, source)
            VALUES (:cid, :d, :t, :v, :src)
            ON CONFLICT (company_id, action_date, action_type, source) DO UPDATE SET value = EXCLUDED.value"""), rows)
    return len(rows)


def corporate_actions(s: Session, company_id: int, since: date | None = None) -> list[dict[str, Any]]:
    """One row per (date, type): a provider-reported adjustment wins over others for the same event."""
    rows = s.execute(text("""
        SELECT DISTINCT ON (action_date, action_type) action_date, action_type, value, source
        FROM corporate_actions WHERE company_id = :c AND (CAST(:since AS date) IS NULL OR action_date >= CAST(:since AS date))
        ORDER BY action_date, action_type, CASE source WHEN 'tiingo' THEN 0 ELSE 1 END"""),
        {"c": company_id, "since": since}).mappings()
    return [dict(r) for r in rows]


def price_sources(s: Session, company_id: int) -> dict[str, tuple[date, date, int]]:
    return {r.source: (r.first, r.last, r.n) for r in s.execute(text("""
        SELECT source, min(trade_date) AS first, max(trade_date) AS last, count(*) AS n
        FROM daily_prices WHERE company_id = :c GROUP BY source"""), {"c": company_id})}


def prices(s: Session, company_id: int, start: date | None, end: date | None) -> dict[str, Any]:
    """Adjusted daily closes. Long-history provider rows are used where they exist; whole-market rows
    fill any later days. Raw closes are adjusted from corporate actions (see adjust.py)."""
    srcs = price_sources(s, company_id)
    if not srcs:
        return {"source": None, "rows": []}
    raw = s.execute(text("""
        SELECT DISTINCT ON (trade_date) trade_date, close, adj_close, source
        FROM daily_prices WHERE company_id = :c
        ORDER BY trade_date, CASE source WHEN 'tiingo' THEN 0 ELSE 1 END"""), {"c": company_id}).all()
    closes = [(r.trade_date, Decimal(r.close)) for r in raw]
    acts = [(a["action_date"], a["action_type"], Decimal(a["value"])) for a in corporate_actions(s, company_id)]
    adjusted = adjust_closes(closes, acts)
    # Prefer the provider's adjusted close when every row has one (identical method, provider-checked)
    if all(r.adj_close is not None for r in raw):
        adjusted = [(r.trade_date, Decimal(r.close), Decimal(r.adj_close)) for r in raw]
    rows = [{"date": d.isoformat(), "close": float(c), "adj_close": float(a)} for d, c, a in adjusted
            if (start is None or d >= start) and (end is None or d <= end)]
    used = sorted({r.source for r in raw if (start is None or r.trade_date >= start)
                   and (end is None or r.trade_date <= end)})
    return {"source": "+".join(used) or None, "rows": rows}


# ------------------------------------------------------------------ peer groups
def ensure_seed_groups(s: Session) -> int:
    ids = ticker_ids(s)
    added = 0
    for name, (desc, tickers) in SEED_GROUPS.items():
        gid = s.execute(text("""INSERT INTO peer_groups (name, description) VALUES (:n, :d)
                                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"""),
                        {"n": name, "d": desc}).scalar_one()
        for t in tickers:
            if t in ids:
                added += s.execute(text("""INSERT INTO peer_group_members (group_id, company_id) VALUES (:g, :c)
                                           ON CONFLICT DO NOTHING"""), {"g": gid, "c": ids[t]}).rowcount  # type: ignore[attr-defined]
    return added


def list_groups(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text("""
        SELECT g.name, g.description, coalesce(array_agg(c.ticker ORDER BY c.ticker)
               FILTER (WHERE c.ticker IS NOT NULL), '{}') AS tickers
        FROM peer_groups g LEFT JOIN peer_group_members m ON m.group_id = g.id
        LEFT JOIN companies c ON c.id = m.company_id GROUP BY g.id ORDER BY g.name""")).mappings()
    return [dict(r) for r in rows]


def get_group(s: Session, name: str) -> dict[str, Any] | None:
    return next((g for g in list_groups(s) if g["name"].lower() == name.lower()), None)


def put_group(s: Session, name: str, description: str | None, tickers: list[str]) -> tuple[dict[str, Any], list[str]]:
    ids = ticker_ids(s)
    unknown = [t for t in tickers if t.upper() not in ids]
    gid = s.execute(text("""INSERT INTO peer_groups (name, description) VALUES (:n, :d)
                            ON CONFLICT (name) DO UPDATE SET description = EXCLUDED.description RETURNING id"""),
                    {"n": name, "d": description}).scalar_one()
    s.execute(text("DELETE FROM peer_group_members WHERE group_id = :g"), {"g": gid})
    for t in tickers:
        if t.upper() in ids:
            s.execute(text("INSERT INTO peer_group_members VALUES (:g, :c) ON CONFLICT DO NOTHING"),
                      {"g": gid, "c": ids[t.upper()]})
    group = get_group(s, name)
    assert group is not None
    return group, unknown


# ------------------------------------------------------------------ ingestion runs
def create_run(s: Session, job: str, source: str, params: dict[str, Any]) -> int:
    return int(s.execute(text("""INSERT INTO ingestion_runs (job, source, params, status)
                                 VALUES (:j, :s, CAST(:p AS jsonb), 'running') RETURNING id"""),
                         {"j": job, "s": source, "p": json.dumps(params, default=str)}).scalar_one())


def update_run(s: Session, run_id: int, *, rows: int | None = None, progress: dict[str, Any] | None = None) -> None:
    s.execute(text("""UPDATE ingestion_runs SET rows_written = coalesce(:r, rows_written),
                      progress = coalesce(CAST(:p AS jsonb), progress) WHERE id = :i"""),
              {"i": run_id, "r": rows, "p": json.dumps(progress, default=str) if progress is not None else None})


def finish_run(s: Session, run_id: int, status: str, rows: int, error: str | None = None) -> None:
    s.execute(text("""UPDATE ingestion_runs SET status = :st, rows_written = :r, error = :e, finished_at = now()
                      WHERE id = :i"""), {"i": run_id, "st": status, "r": rows, "e": error})


def running_run(s: Session, job: str) -> int | None:
    return s.execute(text("SELECT id FROM ingestion_runs WHERE job = :j AND status = 'running' "
                          "ORDER BY id DESC LIMIT 1"), {"j": job}).scalar_one_or_none()


def fail_interrupted_runs(s: Session) -> int:
    return int(s.execute(text("""UPDATE ingestion_runs SET status = 'failed', finished_at = now(),
                                 error = 'interrupted by service restart' WHERE status = 'running'""")).rowcount)  # type: ignore[attr-defined]


def get_run(s: Session, run_id: int) -> dict[str, Any] | None:
    row = s.execute(text("SELECT * FROM ingestion_runs WHERE id = :i"), {"i": run_id}).mappings().first()
    return dict(row) if row else None


def list_runs(s: Session, limit: int) -> list[dict[str, Any]]:
    return [dict(r) for r in s.execute(text("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT :l"),
                                       {"l": limit}).mappings()]


# ------------------------------------------------------------------ whole-market days + free-plan guard
def loaded_days(s: Session, source: str, since: date) -> set[date]:
    return {r[0] for r in s.execute(text("SELECT trade_date FROM market_days_loaded WHERE source = :s "
                                         "AND trade_date >= :d"), {"s": source, "d": since})}


def mark_day_loaded(s: Session, source: str, day: date, rows: int) -> None:
    s.execute(text("""INSERT INTO market_days_loaded (source, trade_date, rows) VALUES (:s, :d, :r)
                      ON CONFLICT (source, trade_date) DO UPDATE SET rows = EXCLUDED.rows, loaded_at = now()"""),
              {"s": source, "d": day, "r": rows})


def claim_symbol(s: Session, provider: str, symbol: str, cap: int, now: datetime) -> bool:
    """Record use of `symbol` this month; False if that would exceed the plan's monthly cap."""
    month = now.strftime("%Y-%m")
    used = s.execute(text("SELECT symbol FROM provider_symbol_usage WHERE provider = :p AND month = :m"),
                     {"p": provider, "m": month}).scalars().all()
    if symbol in used:
        return True
    if len(used) >= cap:
        return False
    s.execute(text("INSERT INTO provider_symbol_usage VALUES (:p, :m, :s) ON CONFLICT DO NOTHING"),
              {"p": provider, "m": month, "s": symbol})
    return True


def group_member_ids(s: Session) -> list[tuple[int, str]]:
    return [(r.id, r.ticker) for r in s.execute(text("""
        SELECT DISTINCT c.id, c.ticker FROM peer_group_members m JOIN companies c ON c.id = m.company_id
        ORDER BY c.ticker"""))]

