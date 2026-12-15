import contextlib
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finn_book.domain.errors import ValidationError
from finn_book.domain.money import (
    MAX_CENTS,
    format_brl,
    format_decimal_input,
    format_percent,
    format_price,
    format_quantity,
    parse_brl,
    parse_price,
    parse_quantity,
    to_price_e6,
)


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("1.500", 150_000),  # H1: was saved as 1.50
        ("1500,50", 150_050),  # H1: used to crash
        ("1.500,50", 150_050),
        ("R$ 10", 1_000),
        (" r$10,5 ", 1_050),
        ("R$ 1.234.567,89", 123_456_789),
        ("0,01", 1),
        ("1000", 100_000),
    ],
)
def test_h1_parses_brazilian_amounts(text, cents):
    assert parse_brl(text) == cents


@pytest.mark.parametrize(
    "text",
    [
        "1000.50",
        "12.345,678",
        "0.500",
        "1.50",
        "1,500.00",
        "nan",
        "inf",
        "-500",
        "0",
        "0,00",
        "",
        " ",
        None,
        "1e12",
        "12..000",
        "1.00.000",
        "١٢",
        "10,",
        ",50",
        "999999999999999999",
        "1" * 5000,
    ],
)
def test_h1_rejects_invalid_or_ambiguous_amounts(text):
    with pytest.raises(ValidationError):
        parse_brl(text)


@given(st.integers(min_value=1, max_value=MAX_CENTS))
def test_money_round_trips(cents):
    assert parse_brl(format_brl(cents)) == cents
    assert parse_brl(format_decimal_input(cents, 2)) == cents


@given(st.text())
def test_parser_only_ever_raises_validation_error(text):
    with contextlib.suppress(ValidationError):
        assert 0 < parse_brl(text) <= MAX_CENTS


def test_formatting():
    assert format_brl(0) == "R$ 0,00"
    assert format_brl(-123_456) == "-R$ 1.234,56"
    assert format_price(9_271_000) == "R$ 9,271"
    assert format_price(28_390_000) == "R$ 28,39"
    assert format_decimal_input(9_271_000, 6) == "9,271"


def test_prices_and_quantities():
    assert parse_price("28,39") == 28_390_000
    assert parse_price("0,000001") == 1
    assert to_price_e6(Decimal("2.3700001")) == 2_370_000
    assert parse_quantity("1.000") == 1000
    assert parse_quantity(300) == 300
    for bad in ("1,5", "0", "-1", None, True, 0):
        with pytest.raises(ValidationError):
            parse_quantity(bad)


def test_percent_and_quantity_format():
    assert format_percent(1234.5) == "+1.234,50%"
    assert format_percent(-0.5) == "-0,50%"
    assert format_percent(-0.001) == "0,00%"
    assert format_quantity(1234) == "1.234"
