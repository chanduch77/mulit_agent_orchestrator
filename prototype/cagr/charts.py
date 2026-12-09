"""Plotly figures for the dashboards.

Conventions: one y-axis per chart (no dual axes), thin marks, colour follows the company
(fixed slot from its position in the group, never its rank), benchmark in neutral grey.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

# Validated categorical order (dataviz reference palette, light mode).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
PRIMARY = SERIES[0]
NEUTRAL = "#8a8a8a"
POSITIVE, NEGATIVE = "#257de0", "#f47230"


def color_map(tickers: list[str]) -> dict[str, str]:
    """Stable colour per ticker (by config order). A 9th+ company reuses neutral grey."""
    return {t: SERIES[i] if i < len(SERIES) else NEUTRAL for i, t in enumerate(tickers)}


def label_positions(xs: pd.Series, ys: pd.Series, frac: float = 0.06) -> list[str]:
    """Direct-label placement that avoids collisions between nearby dots.

    Points within `frac` of the axis span of an already-placed neighbour get the next free slot
    (top, bottom, right, left) instead of stacking labels on top of each other.
    """
    xs, ys = list(xs), list(ys)
    if not xs:
        return []
    sx = (max(xs) - min(xs)) or 1.0
    sy = (max(ys) - min(ys)) or 1.0
    slots = ["top center", "bottom center", "middle right", "middle left"]
    placed: list[tuple[float, float, str]] = []
    out = []
    for x, y in zip(xs, ys, strict=True):
        near = {p for px, py, p in placed if abs(px - x) / sx < frac * 2 and abs(py - y) / sy < frac}
        pos = next((s for s in slots if s not in near), "top center")
        placed.append((x, y, pos))
        out.append(pos)
    return out


def log_ticks(lo: float, hi: float) -> list[float]:
    """Readable 1-2-5 tick values spanning [lo, hi] for a log axis."""
    import math

    if not (lo > 0 and hi > 0):
        return []
    ticks: list[float] = []
    for e in range(math.floor(math.log10(lo)) - 1, math.ceil(math.log10(hi)) + 1):
        for m in (1, 2, 5):
            v = m * 10.0 ** e
            if lo / 10 <= v <= hi * 10:  # plotly hides ticks outside the autorange
                ticks.append(v)
    return ticks


def _log_axis(fig: go.Figure, lo: float, hi: float) -> None:
    vals = log_ticks(lo, hi)
    fig.update_yaxes(type="log", tickvals=vals or None, ticktext=[f"{v:,.4g}" for v in vals] or None)


def _layout(fig: go.Figure, title: str, y_title: str, pct: bool = False, x_title: str | None = None) -> go.Figure:
    fig.update_layout(
        title=title, margin=dict(l=10, r=10, t=50, b=10), hovermode="closest",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0),
        xaxis_title=x_title, yaxis_title=y_title,
    )
    if pct:
        fig.update_yaxes(tickformat=".0%")
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.2)", zerolinecolor="rgba(128,128,128,0.5)")
    return fig


def growth_scatter(df: pd.DataFrame, years: int, bench_tsr: float | None, bench_name: str) -> go.Figure:
    """TSR CAGR (y) vs revenue CAGR (x), one labelled dot per company."""
    x, y = f"revenue_cagr_{years}y", f"tsr_cagr_{years}y"
    d = df.dropna(subset=[x, y])
    fig = go.Figure(go.Scatter(
        x=d[x], y=d[y], mode="markers+text", text=d["ticker"], textposition=label_positions(d[x], d[y]),
        marker=dict(size=12, color=PRIMARY, line=dict(width=2, color="white")),
        customdata=d[["name"]].fillna(""),
        hovertemplate="<b>%{text}</b> %{customdata[0]}<br>Revenue CAGR %{x:.1%}<br>TSR CAGR %{y:.1%}<extra></extra>",
        showlegend=False,
    ))
    if bench_tsr is not None:
        fig.add_hline(y=bench_tsr, line=dict(color=NEUTRAL, dash="dash", width=1.5),
                      annotation_text=f"{bench_name} TSR {bench_tsr:.1%}", annotation_position="bottom right")
    # 45° reference: shareholders earned exactly the revenue growth rate
    if not d.empty:
        lo = min(d[x].min(), d[y].min(), 0)
        hi = max(d[x].max(), d[y].max())
        fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", hoverinfo="skip", showlegend=False,
                                 line=dict(color="rgba(128,128,128,0.35)", width=1, dash="dot")))
    fig = _layout(fig, f"{years}-year TSR CAGR vs revenue CAGR", "TSR CAGR", pct=True, x_title="Revenue CAGR")
    fig.update_xaxes(tickformat=".0%")
    return fig


def trend_with_cagr(s: pd.Series, cagr: float | None, start: pd.Timestamp | None, title: str,
                    y_title: str, kind: str = "bar", log_y: bool = False) -> go.Figure:
    """History as bars (annual) or a line (daily) plus the dashed constant-growth CAGR path."""
    fig = go.Figure()
    if kind == "bar":
        fig.add_bar(x=s.index, y=s.values, name="Actual", marker_color=PRIMARY,
                    hovertemplate="%{x|%Y-%m-%d}<br>%{y:,.4~s}<extra></extra>")
    else:
        fig.add_scatter(x=s.index, y=s.values, name="Actual", mode="lines", line=dict(color=PRIMARY, width=2),
                        hovertemplate="%{x|%Y-%m-%d}<br>%{y:,.2f}<extra></extra>")
    if cagr is not None and start is not None and start in s.index:
        window = s[s.index >= start]
        t_years = (window.index - start).days / 365.25
        path = float(s.loc[start]) * (1 + cagr) ** t_years
        fig.add_scatter(x=window.index, y=path, name=f"CAGR {cagr:.1%}", mode="lines",
                        line=dict(color=SERIES[1], width=2, dash="dash"),
                        hovertemplate="CAGR path %{y:,.4~s}<extra></extra>")
    fig = _layout(fig, title, y_title)
    if log_y and not s.empty:
        _log_axis(fig, float(s.min()), float(s.max()))
    return fig


def rebased_lines(prices: dict[str, pd.Series], colors: dict[str, str], benchmark: str, title: str) -> go.Figure:
    """Growth of 100 from a common start date; benchmark drawn dashed grey."""
    fig = go.Figure()
    for t, s in prices.items():
        if s.empty:
            continue
        is_bench = t == benchmark
        fig.add_scatter(
            x=s.index, y=100 * s / s.iloc[0], name=t, mode="lines",
            line=dict(color=NEUTRAL if is_bench else colors.get(t, NEUTRAL), width=2.5 if is_bench else 2,
                      dash="dash" if is_bench else "solid"),
            hovertemplate=f"<b>{t}</b> %{{x|%Y-%m-%d}}<br>%{{y:,.0f}}<extra></extra>",
        )
    fig = _layout(fig, title, "Growth of 100 (log scale)")
    fig.update_layout(hovermode="x unified")
    rebased = [100 * s / s.iloc[0] for s in prices.values() if not s.empty]
    if rebased:
        _log_axis(fig, min(float(r.min()) for r in rebased), max(float(r.max()) for r in rebased))
    return fig


def excess_bars(df: pd.DataFrame, col: str, title: str) -> go.Figure:
    """Diverging bars: TSR CAGR minus benchmark TSR CAGR."""
    d = df.dropna(subset=[col]).sort_values(col)
    fig = go.Figure(go.Bar(
        x=d[col], y=d["ticker"], orientation="h",
        marker_color=[POSITIVE if v >= 0 else NEGATIVE for v in d[col]],
        text=[f"{v:+.1%}" for v in d[col]], textposition="outside",
        hovertemplate="<b>%{y}</b><br>%{x:+.1%} vs benchmark<extra></extra>",
    ))
    fig = _layout(fig, title, "")
    fig.update_xaxes(tickformat="+.0%", showgrid=True, gridcolor="rgba(128,128,128,0.2)")
    fig.update_yaxes(showgrid=False)
    return fig


def auto_chart(df: pd.DataFrame, chart_type: str, x: str | None, y: str | None, color: str | None,
               title: str) -> go.Figure | None:
    """Chart picked by the LLM for an 'Ask the data' answer. None if the spec doesn't fit the data."""
    if chart_type == "table" or df.empty or not x or not y or x not in df or y not in df:
        return None
    pct = "cagr" in y or y.startswith("excess")
    fig = go.Figure()
    groups = [(None, df)] if not color or color not in df else list(df.groupby(color, sort=False))
    for i, (name, d) in enumerate(groups):
        c = SERIES[i % len(SERIES)] if len(groups) <= len(SERIES) else NEUTRAL
        label = str(name) if name is not None else y
        if chart_type == "bar":
            fig.add_bar(x=d[x], y=d[y], name=label, marker_color=c)
        elif chart_type == "line":
            fig.add_scatter(x=d[x], y=d[y], name=label, mode="lines", line=dict(color=c, width=2))
        else:
            fig.add_scatter(x=d[x], y=d[y], name=label, mode="markers+text",
                            text=d["ticker"] if "ticker" in d else None, textposition="top center",
                            marker=dict(size=11, color=c, line=dict(width=2, color="white")))
    fig.update_layout(showlegend=len(groups) > 1)
    return _layout(fig, title, y, pct=pct, x_title=x)
