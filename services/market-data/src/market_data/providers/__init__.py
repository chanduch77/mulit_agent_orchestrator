"""Provider adapters. Every source sits behind a small typed interface so it can be swapped
(spec: "Wrap every source behind a common DataProvider interface")."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class ListedCompany:
    ticker: str          # canonical form: class shares with '-' (BRK-B)
    name: str
    cik: int
    exchange: str        # NYSE | NASDAQ


@dataclass(frozen=True)
class Bar:
    ticker: str
    trade_date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal
    adj_close: Decimal | None
    volume: int | None


@dataclass(frozen=True)
class CorporateAction:
    ticker: str
    action_date: date
    action_type: str     # dividend | split
    value: Decimal       # cash per share | split ratio new/old


class ProviderError(RuntimeError):
    """The provider refused or failed (bad key, plan limit, outage)."""


class PriceHistoryProvider(Protocol):
    name: str

    def history(self, ticker: str, start: date, end: date | None = None) -> tuple[list[Bar], list[CorporateAction]]: ...


def canonical_ticker(raw: str) -> str:
    """'BRK.B' / 'brk-b' -> 'BRK-B' (SEC and Tiingo style)."""
    return raw.strip().upper().replace(".", "-").replace("/", "-")


def dec(v: object) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


class MinInterval:
    """Thread-safe spacing between calls (free plans: Massive 5/min, SEC <= 10/s)."""

    def __init__(self, seconds: float, sleep: object = time.sleep, clock: object = time.monotonic) -> None:
        self.seconds = seconds
        self._lock = threading.Lock()
        self._last = -1e18
        self._sleep = sleep
        self._clock = clock

    def wait(self) -> None:
        with self._lock:
            now = self._clock()  # type: ignore[operator]
            delay = self._last + self.seconds - now
            if delay > 0:
                self._sleep(delay)  # type: ignore[operator]
            self._last = self._clock()  # type: ignore[operator]
