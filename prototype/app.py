"""Streamlit dashboards:  streamlit run app.py"""
from __future__ import annotations

import logging
import os

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from cagr import charts, db
from cagr.ask import AskError, ask
from cagr.config import load_config
from cagr.pipeline import benchmark_tickers, refresh

load_dotenv()
logging.basicConfig(level=logging.INFO)
st.set_page_config(page_title="CAGR & TSR dashboards", layout="wide")

cfg = load_config()
DB = cfg.db_file
METRIC_LABELS = {"tsr_cagr": "TSR CAGR", "revenue_cagr": "Revenue CAGR",
                 "net_income_cagr": "Net income CAGR", "eps_cagr": "EPS CAGR", "excess_tsr": "Excess TSR"}


# ------------------------------------------------------------------ data access (cached per session)
@st.cache_data(show_spinner=False)
def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    with db.session(DB, read_only=True) as con:
        return con.execute(sql, list(params)).df()


@st.cache_data(show_spinner=False)
def series(ticker: str, kind: str) -> pd.Series:
    with db.session(DB, read_only=True) as con:
        return db.load_prices(con, ticker) if kind == "price" else db.load_fundamental(con, ticker, kind)


def has_data() -> bool:
    try:
        return not q("SELECT 1 FROM metrics LIMIT 1").empty and not q("SELECT 1 FROM group_metrics LIMIT 1").empty
    except Exception:  # noqa: BLE001 - views missing before first refresh
        return False


def pct_table(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if "cagr" in c or c.startswith("excess"):
            fmt = "{:+.1%}" if c.startswith("excess") else "{:.1%}"
            out[c] = out[c].map(lambda v, fmt=fmt: None if pd.isna(v) else fmt.format(v))
    return out


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("Settings")
    group_name = st.selectbox("Company group", [g.name for g in cfg.groups])
    group = cfg.group(group_name)
    if group.description:
        st.caption(group.description)
    years = st.radio("Horizon (years)", cfg.settings.cagr_years, index=min(1, len(cfg.settings.cagr_years) - 1),
                     horizontal=True)
    benches = benchmark_tickers(cfg)
    bench = st.selectbox("Benchmark", benches, index=benches.index(cfg.settings.default_benchmark)
                         if cfg.settings.default_benchmark in benches else 0,
                         help="^SP500TR = S&P 500 total return (dividends reinvested); ^GSPC = price index.")
    st.divider()
    force = st.checkbox("Ignore cache (force re-download)")
    if st.button("Refresh data", width="stretch"):
        with st.spinner("Fetching stale data and recomputing metrics..."):
            out = refresh(cfg, force=force)
        st.cache_data.clear()
        st.success(f"Prices updated: {len(out['prices'])}, fundamentals updated: {len(out['fundamentals'])}")
    st.caption("Edit config/groups.yaml to add groups, then refresh.")

st.title("Company growth & shareholder returns")

if not has_data():
    st.info("No data yet. Click **Refresh data** in the sidebar (first run takes ~30 seconds).")
    st.stop()

Y = years
gm = q("SELECT * FROM group_metrics WHERE group_name = ?", (group_name,))
bench_row = q("SELECT * FROM metrics_wide WHERE ticker = ?", (bench,))
bench_tsr = None if bench_row.empty or pd.isna(bench_row[f"tsr_cagr_{Y}y"].iloc[0]) else float(bench_row[f"tsr_cagr_{Y}y"].iloc[0])
colors = charts.color_map(group.tickers)

tab_overview, tab_drill, tab_bench, tab_ask = st.tabs(
    ["Group overview", "Company drill-down", "Benchmark", "Ask the data"])

# ------------------------------------------------------------------ 1. group overview
with tab_overview:
    tsr_col, rev_col = f"tsr_cagr_{Y}y", f"revenue_cagr_{Y}y"
    ranked = gm.sort_values(tsr_col, ascending=False, na_position="last")
    best = ranked.dropna(subset=[tsr_col]).head(1)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Companies", len(gm))
    c2.metric(f"Median {Y}y TSR CAGR", "-" if gm[tsr_col].dropna().empty else f"{gm[tsr_col].median():.1%}")
    c3.metric(f"{bench} {Y}y TSR CAGR", "-" if bench_tsr is None else f"{bench_tsr:.1%}")
    if not best.empty:
        c4.metric("Best TSR", best["ticker"].iloc[0], f"{best[tsr_col].iloc[0]:.1%} a year")

    missing = gm[gm[rev_col].isna()]["ticker"].tolist()
    st.plotly_chart(charts.growth_scatter(gm, Y, bench_tsr, bench), width="stretch")
    if missing:
        st.caption(f"Not plotted (no {Y}-year revenue history): {', '.join(missing)}. "
                   "Non-US companies only have ~4 years of statements - try the 3-year horizon.")
    st.caption("Dotted diagonal: TSR equal to revenue growth. Above it, shareholders earned more than "
               "the business grew (multiple expansion, margins, buybacks); below it, less.")

    st.subheader(f"Ranked by {Y}-year TSR CAGR")
    cols = ["ticker", "name", tsr_col, f"excess_tsr_{Y}y", rev_col, f"net_income_cagr_{Y}y", f"eps_cagr_{Y}y"]
    table = ranked[cols].reset_index(drop=True)
    table.index += 1
    st.dataframe(pct_table(table).rename(columns=lambda c: METRIC_LABELS.get(c.rsplit("_", 1)[0], c)
                                         if c.endswith(f"_{Y}y") else c.title()),
                 width="stretch")
    with st.expander("All horizons"):
        st.dataframe(pct_table(gm.drop(columns=["group_name"])), width="stretch", hide_index=True)

# ------------------------------------------------------------------ 2. company drill-down
with tab_drill:
    labels = {r.ticker: f"{r.ticker} - {r.name}" if r.name else r.ticker for r in gm.itertuples()}
    ticker = st.selectbox("Company", group.tickers, format_func=lambda t: labels.get(t, t))
    m = q("SELECT metric, years, value, start_date, end_date FROM metrics WHERE ticker = ?", (ticker,))
    cur = q("SELECT currency, fundamentals_source FROM companies WHERE ticker = ?", (ticker,))
    currency = cur["currency"].iloc[0] if not cur.empty and cur["currency"].iloc[0] else ""

    def metric_for(metric: str) -> tuple[float | None, pd.Timestamp | None]:
        r = m[(m.metric == metric) & (m.years == Y)]
        if r.empty or pd.isna(r["value"].iloc[0]):
            return None, None
        return float(r["value"].iloc[0]), pd.Timestamp(r["start_date"].iloc[0])

    k = st.columns(4)
    for col, metric in zip(k, ["tsr_cagr", "revenue_cagr", "net_income_cagr", "eps_cagr"], strict=True):
        v, _ = metric_for(metric)
        col.metric(f"{Y}y {METRIC_LABELS[metric]}", "n/a" if v is None else f"{v:.1%}")

    price = series(ticker, "price")
    v, start = metric_for("tsr_cagr")
    if not price.empty:
        lookback = price[price.index >= price.index[-1] - pd.DateOffset(years=max(cfg.settings.cagr_years))]
        st.plotly_chart(charts.trend_with_cagr(lookback, v, start, f"{ticker} total-return price (dividend-adjusted)",
                                               f"Adjusted close {currency}", kind="line", log_y=True),
                        width="stretch")
    left, right = st.columns(2)
    for col, kind, metric, title in [(left, "revenue", "revenue_cagr", "Revenue"),
                                     (right, "eps_diluted", "eps_cagr", "Diluted EPS (split-adjusted)")]:
        s = series(ticker, kind)
        v, start = metric_for(metric)
        with col:
            if s.empty:
                st.info(f"No {title.lower()} history for {ticker}.")
            else:
                st.plotly_chart(charts.trend_with_cagr(s.tail(15), v, start, title, currency), width="stretch")
    ni = series(ticker, "net_income")
    if not ni.empty:
        v, start = metric_for("net_income_cagr")
        st.plotly_chart(charts.trend_with_cagr(ni.tail(15), v, start, "Net income", currency), width="stretch")
    if not cur.empty:
        st.caption(f"Fundamentals source: {cur['fundamentals_source'].iloc[0] or 'n/a'}. "
                   "Dashed line = constant growth at the CAGR from the start of the window.")

# ------------------------------------------------------------------ 3. benchmark
with tab_bench:
    st.markdown(f"Each company's dividend-adjusted return vs **{bench}** over the last **{Y} years**.")
    picks = st.multiselect("Companies", group.tickers, default=group.tickers)
    data: dict[str, pd.Series] = {}
    bench_px = series(bench, "price")
    if bench_px.empty:
        st.warning(f"No prices for {bench}. Click Refresh data.")
    else:
        start = bench_px.index[-1] - pd.DateOffset(years=Y)
        for t in picks + [bench]:
            s = series(t, "price")
            s = s[s.index >= start]
            if not s.empty and s.index[0] - start <= pd.Timedelta(days=31):
                data[t] = s
        too_short = [t for t in picks if t not in data]
        st.plotly_chart(charts.rebased_lines(data, colors, bench, f"Growth of 100 over {Y} years"),
                        width="stretch")
        if too_short:
            st.caption(f"Less than {Y} years of prices: {', '.join(too_short)}")
        # excess vs the *selected* benchmark (group_metrics uses the default one)
        ex = gm[gm.ticker.isin(picks)][["ticker", f"tsr_cagr_{Y}y"]].copy()
        if bench_tsr is not None:
            ex["excess"] = ex[f"tsr_cagr_{Y}y"] - bench_tsr
            st.plotly_chart(charts.excess_bars(ex, "excess", f"{Y}y TSR CAGR minus {bench} ({bench_tsr:.1%})"),
                            width="stretch")
        if any(t.endswith((".NS", ".BO")) for t in picks):
            st.caption("Indian listings return in INR; the S&P 500 in USD. For a local comparison add ^NSEI "
                       "(Nifty 50) to `benchmarks` in config/groups.yaml.")

# ------------------------------------------------------------------ 4. ask the data
with tab_ask:
    st.markdown("Ask a question in plain English. Claude writes SQL over the DuckDB tables, "
                "the app runs it **read-only**, and shows the answer, the query and a chart.")
    examples = ["Which bank had the best 5-year TSR?",
                "Rank US Big Tech by 10-year EPS CAGR",
                "Which companies beat the S&P 500 over 3 years in every group?",
                "Compare median 5-year revenue CAGR by group",
                "Show NVDA and MSFT monthly prices since 2020"]
    ex = st.selectbox("Examples", [""] + examples)
    question = st.text_input("Your question", value=ex, placeholder="e.g. which bank had the best 5-year TSR?")
    has_key = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))
    if not has_key:
        st.warning("Set ANTHROPIC_API_KEY in your environment or .env file to use this tab.")
    if st.button("Ask", type="primary", disabled=not question or not has_key):
        with st.spinner("Thinking..."):
            try:
                res = ask(question, cfg)
            except AskError as e:
                st.error(str(e))
                st.stop()
            except Exception as e:  # noqa: BLE001 - surface API/auth errors to the user
                st.error(f"{type(e).__name__}: {e}")
                st.stop()
        st.success(res.answer)
        df = res.frame()
        fig = charts.auto_chart(df, res.plan.chart_type, res.plan.x, res.plan.y, res.plan.color, res.plan.title)
        if fig is not None:
            st.plotly_chart(fig, width="stretch")
        st.dataframe(pct_table(df), width="stretch", hide_index=True)
        with st.expander("SQL"):
            st.code(res.plan.sql, language="sql")
