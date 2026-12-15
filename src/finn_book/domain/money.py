"""Brazilian number parsing and formatting.

Money is an integer number of centavos; unit prices are integer micro-reais.
A dot is only ever a thousands separator and a comma the decimal one, so
ambiguous input such as `1000.50` is rejected instead of guessed.
"""

import re
from decimal import Decimal
from fractions import Fraction

from finn_book.domain.errors import ValidationError

PRICE_SCALE = 1_000_000
MAX_CENTS = 99_999_999_999_999  # R$ 999.999.999.999,99
MAX_PRICE_E6 = 1_000_000 * PRICE_SCALE
MAX_QUANTITY = 10_000_000_000

_NUMBER = re.compile(r"(?P<whole>[1-9][0-9]{0,2}(?:\.[0-9]{3})+|[0-9]+)(?:,(?P<frac>[0-9]+))?")
_MAX_INPUT = 40


def _parse(text: str | None, places: int, label: str) -> int:
    cleaned = "".join((text or "").split())
    if cleaned[:2].lower() == "r$":
        cleaned = cleaned[2:]
    if not cleaned:
        raise ValidationError(f"Informe {label}.")
    match = _NUMBER.fullmatch(cleaned) if len(cleaned) <= _MAX_INPUT else None
    if not match or len(match["frac"] or "") > places:
        raise ValidationError(
            f"Não entendi {label}. Use vírgula para decimais e ponto só para milhares, como 1.500,50."
        )
    return int(match["whole"].replace(".", "") + (match["frac"] or "").ljust(places, "0"))


def _check_range(value: int, maximum: int, label: str) -> int:
    if not 0 < value <= maximum:
        raise ValidationError(f"O campo {label} deve ser maior que zero e estar dentro do limite aceito.")
    return value


def parse_brl(text: str | None) -> int:
    return _check_range(_parse(text, 2, "o valor"), MAX_CENTS, "valor")


def parse_signed_brl(text: str | None) -> int:
    """An amount that may be zero or negative, such as an opening balance."""
    cleaned = "".join((text or "").split())
    sign = -1 if cleaned.startswith("-") else 1
    value = _parse(cleaned.removeprefix("-"), 2, "o saldo")
    return sign * (value if value == 0 else _check_range(value, MAX_CENTS, "saldo"))


def parse_optional_brl(text: str | None) -> int:
    """An optional amount: blank and zero both mean none."""
    if not (text or "").strip():
        return 0
    value = _parse(text, 2, "o valor")
    return value if value == 0 else _check_range(value, MAX_CENTS, "valor")


def parse_price(text: str | None) -> int:
    return _check_range(_parse(text, 6, "o preço"), MAX_PRICE_E6, "preço")


def parse_quantity(value: str | int | None) -> int:
    if isinstance(value, bool):
        raise ValidationError("Informe a quantidade.")
    number = value if isinstance(value, int) else _parse(value, 0, "a quantidade")
    return _check_range(number, MAX_QUANTITY, "quantidade")


def to_price_e6(value: Decimal | Fraction) -> int:
    return round(value * PRICE_SCALE)


def _group(number: int) -> str:
    return f"{number:,}".replace(",", ".")


def _trimmed_fraction(fraction: int, places: int) -> str:
    return f"{fraction:0{places}d}".rstrip("0").ljust(2, "0")


def format_brl(cents: int | Fraction) -> str:
    rounded = round(cents)
    whole, fraction = divmod(abs(rounded), 100)
    return f"{'-' if rounded < 0 else ''}R$ {_group(whole)},{fraction:02d}"


def format_price(price_e6: int | Fraction) -> str:
    whole, fraction = divmod(round(price_e6), PRICE_SCALE)
    return f"R$ {_group(whole)},{_trimmed_fraction(fraction, 6)}"


def format_decimal_input(scaled: int, places: int) -> str:
    """A stored value as the text a user would type to enter it again."""
    whole, fraction = divmod(scaled, 10**places)
    return f"{whole},{_trimmed_fraction(fraction, places)}"


def format_quantity(quantity: int) -> str:
    return _group(quantity)


def format_percent(value: float) -> str:
    if round(value, 2) == 0:
        return "0,00%"
    return f"{value:+,.2f}%".translate(str.maketrans(",.", ".,"))
