"""Deterministic metrics engine. Pure functions only: no I/O, no LLM. Every result carries the exact
inputs used and a quality status, so any number on screen can be traced back and re-calculated.

Formulas (docs/PROJECT_SPEC.md):
  CAGR = (end / start) ** (1 / years) - 1, undefined if start <= 0 or end <= 0
  years = actual elapsed days / 365.25
  TSR CAGR = CAGR of the split + dividend adjusted close; price CAGR uses split-adjusted closes only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise
from typing import Any, Literal

Quality = Literal["ok", "warning", "fail"]
Point = tuple[date, float]

STALE_TRADING_DAYS = 2
OUTLIER_YOY = 3.0            # > 300% year-on-year change is flagged
WINDOW_TOLERANCE_DAYS = 31   # start point may sit this far from (end - years)


@dataclass
class MetricResult:
    metric: str
    window_years: int
    value: float | None
    quality: Quality
    inputs: dict[str, Any] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"metric": self.metric, "window_years": self.window_years, "value": self.value,
                "value_pct": None if self.value is None else f"{self.value * 100:.2f}%",
                "quality_status": self.quality, "inputs": self.inputs, "issues": self.issues}


def cagr(start: float, end: float, years: float) -> float | None:
    if years <= 0 or start <= 0 or end <= 0:
        return None
    return float((end / start) ** (1 / years) - 1)


def years_between(a: date, b: date) -> float:
    return (b - a).days / 365.25


def window(points: list[Point], years: int, tolerance_days: int = WINDOW_TOLERANCE_DAYS) -> tuple[Point, Point] | None:
    """(start, end) points for a `years` window ending at the last point. The start is the observation
    nearest to end - years, within `tolerance_days` (52/53-week fiscal years drift a few days)."""
    pts = sorted(points)
    if len(pts) < 2:
        return None
    end = pts[-1]
    try:
        target = end[0].replace(year=end[0].year - years)
    except ValueError:                                 # 29 February
        target = end[0].replace(year=end[0].year - years, day=28)
    start = min(pts, key=lambda p: abs((p[0] - target).days))
    if abs((start[0] - target).days) > tolerance_days or start[0] >= end[0]:
        return None
    return start, end


def series_cagr(metric: str, points: list[Point], years: int, extra_inputs: dict[str, Any] | None = None) -> MetricResult:
    w = window(points, years)
    if w is None:
        have = f"{years_between(min(points)[0], max(points)[0]):.1f}y" if len(points) >= 2 else f"{len(points)} point(s)"
        return MetricResult(metric, years, None, "fail", {"available_history": have, **(extra_inputs or {})},
                            [f"not enough history for a {years}-year window"])
    (d0, v0), (d1, v1) = w
    yrs = years_between(d0, d1)
    value = cagr(v0, v1, yrs)
    inputs = {"start_date": d0.isoformat(), "start_value": v0, "end_date": d1.isoformat(), "end_value": v1,
              "years": round(yrs, 4), "formula": "(end/start)^(1/years) - 1", **(extra_inputs or {})}
    if value is None:
        return MetricResult(metric, years, None, "fail", inputs,
                            ["CAGR undefined: start or end value is zero or negative"])
    return MetricResult(metric, years, value, "ok", inputs)


# ------------------------------------------------------------------ prices
def split_only_closes(rows: list[tuple[date, float]], splits: list[tuple[date, float]]) -> list[Point]:
    """Raw closes restated to today's share basis (divide by every split ratio dated after the day)."""
    out = []
    for d, close in rows:
        factor = 1.0
        for sd, ratio in splits:
            if sd > d and ratio > 0:
                factor *= ratio
        out.append((d, close / factor))
    return out


def trading_days_between(a: date, b: date) -> int:
    """Weekdays strictly after a, up to and including b (holidays ignored: errs towards 'fresh')."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def price_metrics(adj: list[Point], raw: list[Point], splits: list[tuple[date, float]], windows: list[int],
                  today: date, source: str | None) -> list[MetricResult]:
    results: list[MetricResult] = []
    stale_issue = None
    if adj:
        lag = trading_days_between(max(adj)[0], today)
        if lag > STALE_TRADING_DAYS:
            stale_issue = f"prices are stale: last close {max(adj)[0].isoformat()} ({lag} trading days ago)"
    split_adj = split_only_closes(raw, splits)
    for y in windows:
        for metric, pts in (("tsr_cagr", adj), ("price_cagr", split_adj)):
            r = series_cagr(metric, pts, y, {"price_source": source})
            if stale_issue and r.value is not None:
                r.quality, r.issues = "warning", [*r.issues, stale_issue]
            results.append(r)
    return results


# ------------------------------------------------------------------ fundamentals
def split_adjust_per_share(facts: list[dict[str, Any]], splits: list[tuple[date, float]]) -> list[Point]:
    """Per-share values are on the share basis in force when filed; divide by every later split."""
    out = []
    for f in facts:
        filed = f.get("filed_at") or f["period_end"]
        factor = 1.0
        for sd, ratio in splits:
            if sd > filed and ratio > 0:
                factor *= ratio
        out.append((f["period_end"], float(f["value"]) / factor))
    return out


def annual_checks(metric: str, pts: list[Point], years: int) -> list[str]:
    """Validation rules on an annual series inside the window: missing periods, outliers, split jumps."""
    issues = []
    pts = sorted(pts)
    if pts:
        end = pts[-1][0]
        try:
            start = end.replace(year=end.year - years)
        except ValueError:
            start = end.replace(year=end.year - years, day=28)
        pts = [p for p in pts if p[0] >= start - timedelta(days=WINDOW_TOLERANCE_DAYS)]
    for (d0, v0), (d1, v1) in pairwise(pts):
        if (d1 - d0).days > 400:
            issues.append(f"missing fiscal year between {d0.isoformat()} and {d1.isoformat()}")
        if v0 > 0 and v1 > 0:
            ratio = v1 / v0
            if ratio > 1 + OUTLIER_YOY or ratio < 1 / (1 + OUTLIER_YOY):
                kind = "possible unadjusted split" if metric.startswith("eps") else "outlier"
                issues.append(f"{kind}: {metric} moved {ratio:.2f}x from {d0.isoformat()} to {d1.isoformat()}")
    return issues


FUNDAMENTAL_CAGRS = ("revenue", "net_income", "eps_diluted", "operating_income", "operating_cash_flow")


def fundamental_metrics(facts: dict[str, list[dict[str, Any]]], splits: list[tuple[date, float]],
                        windows: list[int]) -> list[MetricResult]:
    results: list[MetricResult] = []
    for metric in FUNDAMENTAL_CAGRS:
        rows = facts.get(metric, [])
        if metric.startswith("eps"):
            pts = split_adjust_per_share(rows, splits)
        else:
            pts = [(f["period_end"], float(f["value"])) for f in rows]
        refs = {f["period_end"].isoformat(): f.get("source_ref") for f in rows}
        for y in windows:
            if not pts:
                results.append(MetricResult(f"{metric}_cagr", y, None, "fail", {},
                                            [f"no annual {metric} reported to the SEC"]))
                continue
            r = series_cagr(f"{metric}_cagr", pts, y)
            if r.value is not None:
                r.inputs["source"] = "sec_edgar"
                r.inputs["filings"] = {k: refs.get(k) for k in (r.inputs["start_date"], r.inputs["end_date"])}
                issues = annual_checks(metric, pts, y)
                if issues:
                    r.quality, r.issues = "warning", issues
            results.append(r)
    return results


def latest_margins(facts: dict[str, list[dict[str, Any]]]) -> list[MetricResult]:
    """Gross / operating / net margin for each of the last 5 fiscal years (window_years = 0)."""
    revenue = {f["period_end"]: float(f["value"]) for f in facts.get("revenue", [])}
    out: list[MetricResult] = []
    for name, numer in (("gross_margin", "gross_profit"), ("operating_margin", "operating_income"),
                        ("net_margin", "net_income")):
        series = []
        for f in facts.get(numer, []):
            rev = revenue.get(f["period_end"])
            if rev and rev > 0:
                series.append({"period_end": f["period_end"].isoformat(), "fiscal_year": f.get("fiscal_year"),
                               "value": float(f["value"]) / rev})
        series = sorted(series, key=lambda r: r["period_end"])[-5:]
        if series:
            out.append(MetricResult(name, 0, series[-1]["value"], "ok",
                                    {"formula": f"{numer} / revenue", "series": series, "source": "sec_edgar"}))
    return out


# ------------------------------------------------------------------ calculator (for the agent & documents)
CalcOp = Literal["cagr", "growth", "margin", "ratio", "per_share", "difference", "sum", "average", "percent_of"]


def calculate(op: CalcOp, values: dict[str, Any]) -> dict[str, Any]:
    """The agent never does arithmetic itself: it picks an operation and passes numbers it found."""
    def num(key: str) -> float:
        if key not in values:
            raise ValueError(f"'{op}' needs '{key}'")
        return float(values[key])

    if op == "cagr":
        if "years" in values:
            yrs = num("years")
        elif "start_date" in values and "end_date" in values:
            yrs = years_between(date.fromisoformat(values["start_date"]), date.fromisoformat(values["end_date"]))
        else:
            raise ValueError("'cagr' needs 'years' or 'start_date' and 'end_date'")
        result = cagr(num("start_value"), num("end_value"), yrs)
        if result is None:
            raise ValueError("CAGR is undefined when the start or end value is zero or negative")
        return {"op": op, "result": result, "result_pct": f"{result * 100:.2f}%", "years": round(yrs, 4),
                "formula": "(end_value / start_value)^(1/years) - 1"}
    if op == "growth":
        frm, to = num("from_value"), num("to_value")
        if frm == 0:
            raise ValueError("growth from zero is undefined")
        result = (to - frm) / abs(frm)
        return {"op": op, "result": result, "result_pct": f"{result * 100:.2f}%",
                "formula": "(to_value - from_value) / |from_value|"}
    if op in ("margin", "ratio", "percent_of"):
        d = num("denominator")
        if d == 0:
            raise ValueError("division by zero")
        result = num("numerator") / d
        return {"op": op, "result": result, "result_pct": f"{result * 100:.2f}%", "formula": "numerator / denominator"}
    if op == "per_share":
        shares = num("shares")
        if shares <= 0:
            raise ValueError("shares must be positive")
        return {"op": op, "result": num("amount") / shares, "formula": "amount / shares"}
    if op == "difference":
        return {"op": op, "result": num("a") - num("b"), "formula": "a - b"}
    if op in ("sum", "average"):
        items = [float(v) for v in values.get("values", [])]
        if not items:
            raise ValueError(f"'{op}' needs a non-empty 'values' list")
        total = sum(items)
        return {"op": op, "result": total if op == "sum" else total / len(items),
                "formula": "sum(values)" if op == "sum" else "sum(values) / count"}
    raise ValueError(f"unknown operation {op!r}")


def median(xs: list[float]) -> float | None:
    s = sorted(xs)
    if not s:
        return None
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
