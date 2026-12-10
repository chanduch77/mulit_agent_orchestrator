"""Parse financial numbers as written in documents into value + unit + scale, in code (never by the LLM).

    parse_amount("₹1,23,456 crore")  -> value 1234560000000, unit INR, scale crores
    parse_amount("$4.2bn")           -> value 4200000000,    unit USD, scale billions
    parse_amount("(1,200)")          -> value -1200
    parse_amount("12.5%")            -> value 12.5, unit %
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

SCALES: dict[str, tuple[str, Decimal]] = {
    "thousand": ("thousands", Decimal(10) ** 3), "thousands": ("thousands", Decimal(10) ** 3),
    "k": ("thousands", Decimal(10) ** 3), "000s": ("thousands", Decimal(10) ** 3),
    "lakh": ("lakhs", Decimal(10) ** 5), "lakhs": ("lakhs", Decimal(10) ** 5),
    "lac": ("lakhs", Decimal(10) ** 5), "lacs": ("lakhs", Decimal(10) ** 5),
    "million": ("millions", Decimal(10) ** 6), "millions": ("millions", Decimal(10) ** 6),
    "mn": ("millions", Decimal(10) ** 6), "m": ("millions", Decimal(10) ** 6), "mm": ("millions", Decimal(10) ** 6),
    "crore": ("crores", Decimal(10) ** 7), "crores": ("crores", Decimal(10) ** 7), "cr": ("crores", Decimal(10) ** 7),
    "billion": ("billions", Decimal(10) ** 9), "billions": ("billions", Decimal(10) ** 9),
    "bn": ("billions", Decimal(10) ** 9), "b": ("billions", Decimal(10) ** 9),
    "trillion": ("trillions", Decimal(10) ** 12), "tn": ("trillions", Decimal(10) ** 12),
}
CURRENCIES: dict[str, str] = {
    "$": "USD", "us$": "USD", "usd": "USD", "₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR",
    "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "¥": "JPY", "jpy": "JPY",
}

_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_AMOUNT_RE = re.compile(
    r"(?P<neg_open>\()?\s*(?P<minus>[-−–])?\s*"  # noqa: RUF001 - unicode minus/en dash in PDFs
    r"(?P<cur>US\$|\$|₹|€|£|¥|Rs\.?|USD|INR|EUR|GBP|JPY)?\s*"
    r"(?P<num>" + _NUM + r")\s*"
    r"(?P<pct>%)?\s*"
    r"(?:(?P<scale>trillion|billions?|bn|millions?|mn|mm|crores?|cr|lakhs?|lacs?|thousands?|000s|k|m|b|tn)\b\.?)?\s*"
    r"(?P<neg_close>\))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Amount:
    value: Decimal          # fully scaled (e.g. 4.2bn -> 4200000000)
    raw_number: Decimal     # the number as written (4.2)
    unit: str | None        # USD, INR, %, or None when the text gives no unit
    scale: str              # units, thousands, lakhs, millions, crores, billions, trillions
    text: str               # the exact matched text


def parse_amount(text: str, default_unit: str | None = None, default_scale: str = "units") -> Amount | None:
    """Parse the first amount in `text`. `default_scale` applies when a table header says e.g.
    "(in millions)" and the cell holds a bare number."""
    m = _AMOUNT_RE.search(text)
    if m is None:
        return None
    try:
        raw = Decimal(m.group("num").replace(",", ""))
    except InvalidOperation:
        return None
    negative = bool(m.group("minus")) or bool(m.group("neg_open") and m.group("neg_close"))
    unit: str | None
    if m.group("pct"):
        unit, scale, mult = "%", "units", Decimal(1)
    else:
        cur = m.group("cur")
        unit = CURRENCIES.get(cur.lower(), cur.upper()) if cur else default_unit
        scale_word = (m.group("scale") or "").lower()
        if scale_word:
            scale, mult = SCALES[scale_word]
        else:
            scale = default_scale
            mult = next((f for s, f in SCALES.values() if s == default_scale), Decimal(1))
    value = raw * mult
    return Amount(value=-value if negative else value, raw_number=-raw if negative else raw,
                  unit=unit, scale=scale, text=m.group(0).strip())


_ANY_NUMBER_RE = re.compile(r"(?<![\w.])[-−]?(?:" + _NUM + r")")  # noqa: RUF001


def numbers_in(text: str) -> list[Decimal]:
    """Every plain number in `text` (commas removed), for grounding checks."""
    out: list[Decimal] = []
    for m in _ANY_NUMBER_RE.finditer(text):
        try:
            out.append(Decimal(m.group(0).replace(",", "").replace("−", "-")))  # noqa: RUF001
        except InvalidOperation:
            continue
    return out
