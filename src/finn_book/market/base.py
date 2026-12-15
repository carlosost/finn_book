from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Protocol

from finn_book.domain.errors import DomainError
from finn_book.domain.positions import Split


class QuoteError(DomainError):
    pass


@dataclass(frozen=True)
class Quotes:
    """Split-adjusted closes, with every split between the first close and the fetch date."""

    closes: list[tuple[date, Fraction]]
    splits: list[Split]


class QuoteProvider(Protocol):
    name: str

    def fetch(self, ticker: str, *, is_index: bool, start: date, end: date) -> Quotes: ...
