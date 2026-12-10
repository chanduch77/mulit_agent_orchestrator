"""Split + dividend adjustment of raw closes (backward, CRSP-style), so total return works on
providers that only give raw prices.

    adj_close[t] = close[t] * prod(f_e for every event e with ex-date > t)
      dividend D with ex-date d:  f = 1 - D / close[last trading day before d]
      split ratio R (10 for 10:1): f = 1 / R
The most recent close is left unchanged.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal


def adjust_closes(closes: list[tuple[date, Decimal]],
                  actions: list[tuple[date, str, Decimal]]) -> list[tuple[date, Decimal, Decimal]]:
    """closes: (date, raw close) ascending; actions: (date, 'dividend'|'split', value).
    Returns (date, close, adj_close)."""
    if not closes:
        return []
    by_date: dict[date, list[tuple[str, Decimal]]] = defaultdict(list)
    for d, kind, value in actions:
        by_date[d].append((kind, value))

    out: list[tuple[date, Decimal, Decimal]] = []
    factor = Decimal(1)
    pending: Decimal = Decimal(1)   # factor from events on the date just processed, applies to earlier days
    for i in range(len(closes) - 1, -1, -1):
        d, close = closes[i]
        factor *= pending
        pending = Decimal(1)
        out.append((d, close, close * factor))
        # events with ex-date in (prev_date, d] affect every close before d
        prev_date = closes[i - 1][0] if i > 0 else None
        prev_close = closes[i - 1][1] if i > 0 else None
        for ev_date, evs in by_date.items():
            if ev_date <= d and (prev_date is None or ev_date > prev_date):
                for kind, value in evs:
                    if kind == "split" and value > 0:
                        pending /= value
                    elif kind == "dividend" and prev_close and prev_close > 0 and value < prev_close:
                        pending *= Decimal(1) - value / prev_close
    out.reverse()
    return out
