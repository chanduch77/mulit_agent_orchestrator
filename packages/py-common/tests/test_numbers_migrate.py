from decimal import Decimal

import pytest

from py_common.migrate import render
from py_common.numbers import numbers_in, parse_amount


@pytest.mark.parametrize(("text", "value", "unit", "scale"), [
    ("₹1,23,456 crore", Decimal("1234560000000"), "INR", "crores"),
    ("$4.2bn", Decimal("4200000000"), "USD", "billions"),
    ("(1,200)", Decimal("-1200"), None, "units"),
    ("12.5%", Decimal("12.5"), "%", "units"),
    ("Revenue was $6,671.2 million", Decimal("6671200000"), "USD", "millions"),
    ("Rs. 45 lakh", Decimal("4500000"), "INR", "lakhs"),
    ("−3.4%", Decimal("-3.4"), "%", "units"),  # noqa: RUF001 - unicode minus as printed in PDFs
])
def test_parse_amount(text: str, value: Decimal, unit: str | None, scale: str) -> None:
    a = parse_amount(text)
    assert a is not None
    assert (a.value, a.unit, a.scale) == (value, unit, scale)


def test_default_scale_from_table_header() -> None:
    a = parse_amount("6,671", default_unit="USD", default_scale="millions")
    assert a is not None and a.value == Decimal("6671000000")


def test_numbers_in() -> None:
    assert numbers_in("TSR was 26.6% vs 1,234.5 and -3") == [Decimal("26.6"), Decimal("1234.5"), Decimal("-3")]


def test_render_placeholders_keeps_dollar_quoting() -> None:
    sql = "CREATE TABLE t (v vector({{dim}})); DO $$ BEGIN END $$;"
    assert render(sql, {"dim": 384}) == "CREATE TABLE t (v vector(384)); DO $$ BEGIN END $$;"
    with pytest.raises(KeyError):
        render("{{missing}}", {})
