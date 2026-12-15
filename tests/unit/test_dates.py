from datetime import UTC, date, datetime

import pytest

from finn_book.domain.dates import Period, format_date, parse_date, period_for, today
from finn_book.domain.errors import ValidationError

NOW = date(2026, 12, 15)


def test_parse_is_strict():
    assert parse_date("2022-10-02") == date(2022, 10, 2)
    for bad in ("2022-10-2", "2022-02-30", "", None, "02/10/2022", "1800-01-01", "2022-10-02T00:00:00"):
        with pytest.raises(ValidationError):
            parse_date(bad)


def test_h2_period_is_inclusive():
    p = Period(date(2022, 3, 29), date(2022, 3, 31))
    assert p.contains(date(2022, 3, 29)) and p.contains(date(2022, 3, 31))
    assert not p.contains(date(2022, 4, 1))
    with pytest.raises(ValidationError):
        Period(date(2022, 2, 2), date(2022, 2, 1))


@pytest.mark.parametrize(
    ("key", "start", "end"),
    [
        ("month", date(2026, 12, 1), date(2026, 12, 31)),
        ("year", date(2026, 1, 1), date(2026, 12, 31)),
        ("last12", date(2026, 1, 1), date(2026, 12, 31)),
        ("all", None, None),
    ],
)
def test_presets(key, start, end):
    assert period_for(key, NOW) == Period(start, end)


def test_custom_period():
    assert period_for("custom", NOW, "2022-01-02", None) == Period(date(2022, 1, 2), None)


def test_today_uses_sao_paulo_not_utc():
    assert today(datetime(2026, 12, 16, 1, 30, tzinfo=UTC)) == date(2026, 12, 15)


def test_format():
    assert format_date(date(2022, 3, 9)) == "09/03/2022"
