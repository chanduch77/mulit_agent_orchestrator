import pandas as pd
import pytest

import market_data_apis as mda


def test_cagr_basic_and_undefined():
    assert mda.cagr(100, 200, 1) == pytest.approx(1.0)
    assert mda.cagr(100, 121, 2) == pytest.approx(0.1)
    assert mda.cagr(-5, 10, 3) is None
    assert mda.cagr(10, 0, 3) is None
    assert mda.cagr(10, 20, 0) is None


def test_series_cagr_tolerates_52_53_week_fiscal_drift():
    # AAPL-style year ends: the 5y start (2021-09-25) is one day *before* end - 5y.
    idx = pd.to_datetime(["2020-09-26", "2021-09-25", "2022-09-24", "2023-09-30",
                          "2024-09-28", "2025-09-27", "2026-09-26"])
    s = pd.Series([274.5, 365.8, 394.3, 383.3, 391.0, 416.2, 478.0], index=idx)
    v = mda.series_cagr(s, 5)
    assert v is not None
    years = (idx[-1] - idx[1]).days / 365.25
    assert v == pytest.approx((478.0 / 365.8) ** (1 / years) - 1)


def test_series_cagr_none_when_history_too_short():
    s = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2024-03-31", "2025-03-31", "2026-03-31"]))
    assert mda.series_cagr(s, 5) is None
    assert mda.series_cagr(s, 2) == pytest.approx(3.0 ** 0.5 - 1, rel=1e-2)


def _fact(end, val, filed, start=None):
    start = start or str((pd.Timestamp(end) - pd.Timedelta(days=364)).date())
    return {"start": start, "end": end, "val": val, "filed": filed, "form": "10-K", "fp": "FY"}


def test_sec_annual_series_merges_tags_across_switch():
    facts = {"facts": {"us-gaap": {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
            _fact("2021-01-31", 16.7, "2021-02-26"), _fact("2022-01-30", 26.9, "2022-03-18")]}},
        "Revenues": {"units": {"USD": [
            _fact("2023-01-29", 27.0, "2023-02-24"), _fact("2024-01-28", 60.9, "2024-02-21")]}},
    }}}
    s = mda.sec_annual_series(facts, mda.REVENUE_TAGS)
    assert list(s.values) == [16.7, 26.9, 27.0, 60.9]


def test_sec_annual_series_latest_filing_wins_and_skips_quarters():
    facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": [
        _fact("2024-12-31", 100, "2025-02-01"),
        _fact("2024-12-31", 105, "2026-02-01"),  # restated in the next 10-K
        {"start": "2025-01-01", "end": "2025-03-31", "val": 30, "filed": "2025-05-01", "form": "10-K", "fp": "FY"},
    ]}}}}}
    s = mda.sec_annual_series(facts, ["NetIncomeLoss"])
    assert list(s.values) == [105]


def test_split_adjust_uses_filing_date():
    df = pd.DataFrame({
        "end": pd.to_datetime(["2022-01-30", "2023-01-29", "2024-01-28"]),
        "val": [3.85, 0.17, 1.19],  # first value filed before the 10:1 split, the others after
        "filed": pd.to_datetime(["2023-02-24", "2025-02-26", "2026-02-25"]),
    })
    splits = pd.Series([10.0], index=pd.DatetimeIndex(["2024-06-10"], tz="America/New_York"))
    out = mda.split_adjust(df, splits)
    assert list(out.round(3)) == [0.385, 0.17, 1.19]


def test_split_adjust_with_no_splits():
    df = pd.DataFrame({"end": pd.to_datetime(["2024-12-31"]), "val": [2.0], "filed": pd.to_datetime(["2025-02-01"])})
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="America/New_York"))
    assert list(mda.split_adjust(df, empty)) == [2.0]
