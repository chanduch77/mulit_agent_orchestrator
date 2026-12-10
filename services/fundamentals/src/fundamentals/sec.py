"""SEC EDGAR XBRL company facts -> annual financial facts (as reported, with the filing reference).

Rules (each one fixed a real error found while prototyping):
  * Companies change XBRL tags over time (NVDA revenue moved tags in 2022): every listed tag is read
    and merged; for one period end the most recently filed value wins (restatements), and within one
    filing the earlier tag in the list wins.
  * Only full fiscal years from 10-K filings (duration 350-380 days for flow metrics).
  * The fiscal-year label comes from the filing in which the period was the *current* period, so
    52/53-week years and January year-ends get the company's own label.
  * Per-share values are stored as reported; split adjustment happens in analytics, which knows the
    splits and the filing dates.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import httpx

REVENUE_TAGS = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "RevenuesNetOfInterestExpense",            # banks
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
]

# metric -> (tags in priority order, unit, kind)
METRICS: dict[str, tuple[list[str], str, str]] = {
    "revenue": (REVENUE_TAGS, "USD", "duration"),
    "gross_profit": (["GrossProfit"], "USD", "duration"),
    "operating_income": (["OperatingIncomeLoss"], "USD", "duration"),
    "net_income": (["NetIncomeLoss", "ProfitLoss"], "USD", "duration"),
    "eps_basic": (["EarningsPerShareBasic"], "USD/shares", "duration"),
    "eps_diluted": (["EarningsPerShareDiluted"], "USD/shares", "duration"),
    "shares_diluted": (["WeightedAverageNumberOfDilutedSharesOutstanding"], "shares", "duration"),
    "dividends_per_share": (["CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"],
                            "USD/shares", "duration"),
    "operating_cash_flow": (["NetCashProvidedByUsedInOperatingActivities"], "USD", "duration"),
    "capex": (["PaymentsToAcquirePropertyPlantAndEquipment"], "USD", "duration"),
    "total_assets": (["Assets"], "USD", "instant"),
    "total_liabilities": (["Liabilities"], "USD", "instant"),
    "stockholders_equity": (["StockholdersEquity",
                             "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"], "USD", "instant"),
    "cash": (["CashAndCashEquivalentsAtCarryingValue",
              "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"], "USD", "instant"),
    "long_term_debt": (["LongTermDebt", "LongTermDebtNoncurrent"], "USD", "instant"),
}
ANNUAL_FORMS = {"10-K", "10-K/A", "10-KT"}


@dataclass(frozen=True)
class Fact:
    metric: str
    fiscal_year: int
    period_start: date | None
    period_end: date
    value: Decimal
    unit: str
    source_ref: str
    source_tag: str
    filed_at: date
    is_restated: bool


def fiscal_year_labels(gaap: dict[str, Any]) -> dict[date, int]:
    """period end -> fiscal year, from the filings where that end was the current period."""
    latest_end: dict[str, tuple[date, int]] = {}
    for concept in gaap.values():
        for unit_rows in concept.get("units", {}).values():
            for f in unit_rows:
                if f.get("form") not in ANNUAL_FORMS or f.get("fp") != "FY" or not f.get("fy"):
                    continue
                end = date.fromisoformat(f["end"])
                accn = f.get("accn", "")
                if accn not in latest_end or end > latest_end[accn][0]:
                    latest_end[accn] = (end, int(f["fy"]))
    labels: dict[date, int] = {}
    for end, fy in latest_end.values():
        labels.setdefault(end, fy)
    return labels


def _label(labels: dict[date, int], end: date) -> int:
    if end in labels:
        return labels[end]
    near = [d for d in labels if abs((d - end).days) <= 7]   # 52/53-week calendars drift a few days
    return labels[near[0]] if near else end.year


def parse_company_facts(body: dict[str, Any]) -> list[Fact]:
    gaap: dict[str, Any] = body.get("facts", {}).get("us-gaap", {})
    labels = fiscal_year_labels(gaap)
    facts: list[Fact] = []
    for metric, (tags, unit, kind) in METRICS.items():
        candidates: dict[date, list[tuple[date, int, dict[str, Any], str]]] = defaultdict(list)
        for rank, tag in enumerate(tags):
            for f in gaap.get(tag, {}).get("units", {}).get(unit, []):
                if f.get("form") not in ANNUAL_FORMS or f.get("fp") != "FY" or f.get("val") is None:
                    continue
                end = date.fromisoformat(f["end"])
                if kind == "duration":
                    if "start" not in f:
                        continue
                    days = (end - date.fromisoformat(f["start"])).days
                    if not 350 <= days <= 380:
                        continue
                elif "start" in f:
                    continue
                candidates[end].append((date.fromisoformat(f["filed"]), -rank, f, tag))
        for end, rows in candidates.items():
            rows.sort(key=lambda r: (r[0], r[1]))
            filed, _, f, tag = rows[-1]                     # latest filing, then highest-priority tag
            distinct = {Decimal(str(r[2]["val"])) for r in rows}
            facts.append(Fact(
                metric=metric, fiscal_year=_label(labels, end),
                period_start=date.fromisoformat(f["start"]) if "start" in f else None,
                period_end=end, value=Decimal(str(f["val"])), unit=unit, source_ref=f.get("accn", ""),
                source_tag=tag, filed_at=filed, is_restated=len(distinct) > 1))
    facts.sort(key=lambda x: (x.metric, x.period_end))
    return facts


class SecClient:
    def __init__(self, user_agent: str, min_interval_s: float = 0.12, client: httpx.Client | None = None) -> None:
        if not user_agent:
            raise RuntimeError("SEC_USER_AGENT is required by SEC fair-access rules")
        self.http = client or httpx.Client(timeout=60, headers={"User-Agent": user_agent,
                                                                "Accept-Encoding": "gzip, deflate"})
        self.min_interval_s = min_interval_s
        self._last = 0.0

    def company_facts(self, cik: int) -> dict[str, Any] | None:
        """None when SEC has no XBRL facts for this CIK (404)."""
        wait = self._last + self.min_interval_s - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        r = self.http.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        body: dict[str, Any] = r.json()
        return body
