from datetime import date
from decimal import Decimal
from typing import Any

from fundamentals.sec import parse_company_facts


def f(val: float, start: str | None, end: str, filed: str, accn: str, fy: int, form: str = "10-K") -> dict[str, Any]:
    d: dict[str, Any] = {"val": val, "end": end, "filed": filed, "accn": accn, "fy": fy, "fp": "FY", "form": form}
    if start:
        d["start"] = start
    return d


BODY = {"facts": {"us-gaap": {
    # tag switch: old tag for FY2021, new tag for FY2022 (NVDA-style); a restatement of FY2021 in the 2022 filing
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
        f(100.0, "2020-07-01", "2021-06-30", "2021-08-20", "A1", 2021)]}},
    "Revenues": {"units": {"USD": [
        f(101.0, "2020-07-01", "2021-06-30", "2022-08-19", "A2", 2022),
        f(120.0, "2021-07-01", "2022-06-30", "2022-08-19", "A2", 2022),
        f(30.0, "2022-04-01", "2022-06-30", "2022-08-19", "A2", 2022),      # a quarter inside a 10-K: ignored
        f(999.0, "2021-07-01", "2022-06-30", "2022-05-01", "Q3", 2022, form="10-Q")]}},  # 10-Q: ignored
    "EarningsPerShareDiluted": {"units": {"USD/shares": [
        f(3.85, "2021-07-01", "2022-06-30", "2022-08-19", "A2", 2022)]}},
    "Assets": {"units": {"USD": [f(500.0, None, "2022-06-30", "2022-08-19", "A2", 2022)]}},
}}}


def test_merges_tags_latest_filing_wins_and_labels_fiscal_year() -> None:
    facts = {(x.metric, x.period_end): x for x in parse_company_facts(BODY)}
    fy21 = facts[("revenue", date(2021, 6, 30))]
    assert fy21.value == Decimal("101.0") and fy21.is_restated and fy21.source_ref == "A2"
    assert fy21.fiscal_year == 2021          # labelled by the filing where it was the current period
    fy22 = facts[("revenue", date(2022, 6, 30))]
    assert (fy22.value, fy22.fiscal_year, fy22.source_tag) == (Decimal("120.0"), 2022, "Revenues")
    assert facts[("eps_diluted", date(2022, 6, 30))].unit == "USD/shares"
    assert facts[("total_assets", date(2022, 6, 30))].period_start is None
    assert len([x for x in facts if x[0] == "revenue"]) == 2
