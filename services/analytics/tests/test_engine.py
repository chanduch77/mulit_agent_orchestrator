from datetime import date

import pytest

from analytics import engine


def test_cagr_hand_calculated() -> None:
    # 1.1^5 = 1.61051 exactly -> 10% a year
    assert engine.cagr(100, 161.051, 5) == pytest.approx(0.10, abs=1e-12)
    assert engine.cagr(100, 50, 1) == pytest.approx(-0.5)
    assert engine.cagr(0, 10, 3) is None and engine.cagr(-5, 10, 3) is None and engine.cagr(5, 10, 0) is None


def test_window_tolerates_52_53_week_fiscal_years() -> None:
    pts = [(date(2021, 9, 25), 100.0), (date(2022, 9, 24), 110.0), (date(2026, 9, 26), 200.0)]
    w = engine.window(pts, 5)
    assert w is not None and w[0][0] == date(2021, 9, 25)
    assert engine.window(pts, 10) is None


def test_series_cagr_uses_actual_days() -> None:
    pts = [(date(2020, 1, 1), 100.0), (date(2025, 1, 1), 200.0)]
    r = engine.series_cagr("tsr_cagr", pts, 5)
    years = (date(2025, 1, 1) - date(2020, 1, 1)).days / 365.25          # 1827 / 365.25 = 5.00205
    assert r.value == pytest.approx(2 ** (1 / years) - 1)                # 14.8644%, not 14.8698% (exact 5y)
    assert r.inputs["years"] == pytest.approx(5.0021, abs=1e-4) and r.quality == "ok"


def test_negative_start_fails_with_reason() -> None:
    r = engine.series_cagr("net_income_cagr", [(date(2021, 6, 30), -10.0), (date(2026, 6, 30), 50.0)], 5)
    assert r.value is None and r.quality == "fail" and "negative" in r.issues[0]


def test_price_cagr_split_only_vs_tsr() -> None:
    raw = [(date(2021, 1, 4), 400.0), (date(2026, 1, 5), 120.0)]       # 4:1 split in between
    splits = [(date(2023, 6, 1), 4.0)]
    adj = [(date(2021, 1, 4), 90.0), (date(2026, 1, 5), 120.0)]        # provider-adjusted incl. dividends
    res = {r.metric: r for r in engine.price_metrics(adj, raw, splits, [5], date(2026, 1, 6), "tiingo")}
    years = (date(2026, 1, 5) - date(2021, 1, 4)).days / 365.25
    assert res["price_cagr"].value == pytest.approx((120 / 100) ** (1 / years) - 1)
    assert res["tsr_cagr"].value == pytest.approx((120 / 90) ** (1 / years) - 1)
    assert res["tsr_cagr"].quality == "ok"


def test_stale_prices_are_flagged() -> None:
    pts = [(date(2021, 1, 4), 100.0), (date(2026, 1, 5), 150.0)]
    r = engine.price_metrics(pts, pts, [], [5], date(2026, 1, 12), "massive")[0]
    assert r.quality == "warning" and "stale" in r.issues[0]


def test_eps_split_adjusted_by_filing_date() -> None:
    facts = [{"period_end": date(2021, 1, 31), "filed_at": date(2021, 3, 1), "value": 3.85},
             {"period_end": date(2025, 1, 26), "filed_at": date(2025, 3, 1), "value": 2.94}]
    pts = engine.split_adjust_per_share(facts, [(date(2024, 6, 10), 10.0)])
    assert pts == [(date(2021, 1, 31), pytest.approx(0.385)), (date(2025, 1, 26), 2.94)]


def test_annual_checks_flag_gaps_and_outliers() -> None:
    pts = [(date(2019, 12, 31), 10.0), (date(2020, 12, 31), 50.0), (date(2022, 12, 31), 55.0)]
    issues = engine.annual_checks("revenue", pts, 5)
    assert any("missing fiscal year" in i for i in issues) and any("outlier" in i for i in issues)


def test_margins() -> None:
    facts = {"revenue": [{"period_end": date(2025, 6, 28), "value": 7000.0, "fiscal_year": 2025}],
             "net_income": [{"period_end": date(2025, 6, 28), "value": 700.0, "fiscal_year": 2025}]}
    m = engine.latest_margins(facts)
    assert [(x.metric, x.value) for x in m] == [("net_margin", pytest.approx(0.1))]


@pytest.mark.parametrize(("op", "values", "expected"), [
    ("cagr", {"start_value": 100, "end_value": 161.051, "years": 5}, 0.10),
    ("growth", {"from_value": 80, "to_value": 100}, 0.25),
    ("growth", {"from_value": -50, "to_value": -25}, 0.5),
    ("margin", {"numerator": 1.5, "denominator": 6}, 0.25),
    ("per_share", {"amount": 1000, "shares": 250}, 4.0),
    ("difference", {"a": 10, "b": 4}, 6.0),
    ("average", {"values": [1, 2, 3, 4]}, 2.5),
])
def test_calculator(op: engine.CalcOp, values: dict[str, object], expected: float) -> None:
    assert engine.calculate(op, values)["result"] == pytest.approx(expected)


def test_calculator_rejects_undefined() -> None:
    with pytest.raises(ValueError, match="undefined"):
        engine.calculate("cagr", {"start_value": -1, "end_value": 5, "years": 2})
    with pytest.raises(ValueError, match="zero"):
        engine.calculate("ratio", {"numerator": 1, "denominator": 0})
