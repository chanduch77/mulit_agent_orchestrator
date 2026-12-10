from datetime import date
from decimal import Decimal

import pytest

from market_data.adjust import adjust_closes
from market_data.providers import MinInterval, canonical_ticker
from market_data.providers.massive import parse_dividends, parse_grouped, parse_splits
from market_data.providers.sec import parse_universe
from market_data.providers.tiingo import parse_history

D = Decimal


def test_split_adjustment_by_hand() -> None:
    # 2:1 split effective on day 3: earlier closes are halved, the latest is unchanged
    closes = [(date(2026, 1, 5), D(100)), (date(2026, 1, 6), D(102)), (date(2026, 1, 7), D(51))]
    out = adjust_closes(closes, [(date(2026, 1, 7), "split", D(2))])
    assert [a for _, _, a in out] == [D(50), D(51), D(51)]


def test_dividend_adjustment_by_hand() -> None:
    # $1 dividend, ex-date day 2, prior close 100: factor 1 - 1/100 = 0.99 applies to day 1
    closes = [(date(2026, 1, 5), D(100)), (date(2026, 1, 6), D(99))]
    out = adjust_closes(closes, [(date(2026, 1, 6), "dividend", D(1))])
    assert [a for _, _, a in out] == [D(99), D(99)]
    # total return day1 -> day2 is 0% (price fell by exactly the dividend paid)


def test_split_and_dividend_combined() -> None:
    closes = [(date(2026, 1, 5), D(200)), (date(2026, 1, 6), D(100)), (date(2026, 1, 7), D(98))]
    acts = [(date(2026, 1, 6), "split", D(2)), (date(2026, 1, 7), "dividend", D(2))]
    out = adjust_closes(closes, acts)
    # day3: 98; day2: 100 * 0.98 = 98; day1: 200 * 0.98 / 2 = 98
    assert [a for _, _, a in out] == [D(98), D("98.00"), D("98.00")]


def test_canonical_ticker() -> None:
    assert canonical_ticker("brk.b") == "BRK-B"


def test_parse_universe_keeps_nyse_nasdaq_only() -> None:
    body = {"fields": ["cik", "name", "ticker", "exchange"],
            "data": [[320193, "Apple Inc.", "AAPL", "Nasdaq"], [1116132, "Tapestry, Inc.", "TPR", "NYSE"],
                     [1067983, "BERKSHIRE HATHAWAY INC", "BRK.B", "NYSE"], [1, "Otc Co", "OTCX", "OTC"],
                     [2, "No Exchange", "NOEX", None]]}
    out = parse_universe(body)
    assert [(c.ticker, c.exchange) for c in out] == [("AAPL", "NASDAQ"), ("BRK-B", "NYSE"), ("TPR", "NYSE")]


def test_parse_massive() -> None:
    bars = parse_grouped({"results": [{"T": "TPR", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10, "t": 1765227600000},
                                      {"T": "BAD"}]}, date(2025, 12, 8))
    assert len(bars) == 1 and bars[0].close == D("1.5") and bars[0].adj_close is None
    divs = parse_dividends([{"ticker": "TPR", "ex_dividend_date": "2026-12-04", "cash_amount": 0.4625, "currency": "USD"},
                            {"ticker": "X", "ex_dividend_date": "2026-01-01", "cash_amount": 1, "currency": "CAD"}])
    assert [(d.ticker, d.value) for d in divs] == [("TPR", D("0.4625"))]
    splits = parse_splits([{"ticker": "NVDA", "execution_date": "2024-06-10", "split_from": 1, "split_to": 10}])
    assert splits[0].value == D(10)


def test_parse_tiingo() -> None:
    bars, acts = parse_history("TPR", [
        {"date": "2026-12-04T00:00:00.000Z", "close": 60, "adjClose": 59.5, "open": 1, "high": 1, "low": 1,
         "volume": 5, "divCash": 0.4625, "splitFactor": 1.0},
        {"date": "2026-12-05T00:00:00.000Z", "close": 61, "adjClose": 61, "divCash": 0, "splitFactor": 2}])
    assert [b.adj_close for b in bars] == [D("59.5"), D(61)]
    assert [(a.action_type, a.value) for a in acts] == [("dividend", D("0.4625")), ("split", D(2))]


def test_min_interval_spaces_calls() -> None:
    now = [0.0]
    slept: list[float] = []
    lim = MinInterval(12.5, sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)), clock=lambda: now[0])
    lim.wait()
    lim.wait()
    assert slept == [pytest.approx(12.5)]
