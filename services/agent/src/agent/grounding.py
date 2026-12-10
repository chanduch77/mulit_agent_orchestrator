"""Number grounding, done in code: every number in an answer (or passed to the calculator) must match a
number some tool returned, allowing for display rounding, percent form and scale words."""
from __future__ import annotations

import re
from decimal import Decimal

from py_common.numbers import numbers_in

SCALES = [Decimal(1), Decimal(100), Decimal("0.01"), Decimal(10) ** 3, Decimal(10) ** 5, Decimal(10) ** 6,
          Decimal(10) ** 7, Decimal(10) ** 9, Decimal(10) ** 12]
_CITATION_RE = re.compile(r"\[c:[0-9a-fA-F-]+\]")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _decimals(n: Decimal) -> int:
    exp = n.as_tuple().exponent
    return -exp if isinstance(exp, int) and exp < 0 else 0


def is_trivial(n: Decimal) -> bool:
    """Numbers that are words rather than data: years, small counts and window lengths."""
    a = abs(n)
    if a == a.to_integral_value() and (a <= 31 or 1900 <= a <= 2100):
        return True
    return False


def matches(n: Decimal, evidence: list[Decimal]) -> bool:
    a = abs(n)
    tol = Decimal("0.5") * Decimal(10) ** -_decimals(n) + Decimal("1e-9")
    for e in evidence:
        ea = abs(e)
        for s in SCALES:
            # answer may show the evidence scaled (12.4 for 0.124; 6.7 for 6,700,000,000 with "billion")
            if abs(a - ea * s) <= tol or abs(a * s - ea) <= tol * s:
                return True
    return False


def unverified_numbers(answer: str, evidence: list[Decimal]) -> list[str]:
    text = _DATE_RE.sub(" ", _CITATION_RE.sub(" ", answer))
    bad: list[str] = []
    for n in numbers_in(text):
        if is_trivial(n) or matches(n, evidence):
            continue
        s = format(n.normalize(), "f")
        if s not in bad:
            bad.append(s)
    return bad
