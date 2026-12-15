"""Average-cost positions, replayed from nominal (as-traded) trades and splits."""

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from fractions import Fraction

from finn_book.domain.dates import format_date
from finn_book.domain.errors import ValidationError
from finn_book.domain.money import PRICE_SCALE

CENTS_PER_E6 = Fraction(100, PRICE_SCALE)


COST_RESOLUTION = 1_000_000


def _settle(cost: Fraction) -> Fraction:
    """Round to a millionth of a centavo so denominators cannot grow without bound over a long history."""
    return Fraction(round(cost * COST_RESOLUTION), COST_RESOLUTION)


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class Trade:
    id: int
    date: date
    side: Side
    quantity: int
    price_e6: int

    @property
    def value(self) -> Fraction:
        """Gross value in centavos, exact."""
        return self.quantity * self.price_e6 * CENTS_PER_E6


@dataclass(frozen=True)
class Split:
    """`denominator` old shares become `numerator` new ones from `ex_date` on."""

    ex_date: date
    numerator: int
    denominator: int
    cash_in_lieu_cents: int = 0

    @property
    def ratio(self) -> Fraction:
        return Fraction(self.numerator, self.denominator)


@dataclass(frozen=True)
class Position:
    quantity: int = 0
    cost: Fraction = Fraction(0)
    realized: Fraction = Fraction(0)

    @property
    def average(self) -> Fraction:
        return self.cost / self.quantity if self.quantity else Fraction(0)

    def bought(self, trade: Trade) -> "Position":
        return Position(self.quantity + trade.quantity, self.cost + trade.value, self.realized)

    def sold(self, trade: Trade) -> "Position":
        if trade.quantity > self.quantity:
            raise ValidationError(
                f"Venda de {trade.quantity} em {format_date(trade.date)} maior que a posição "
                f"disponível ({self.quantity})."
            )
        # Selling everything takes the exact cost out, so nothing is left over.
        cost_out = self.cost if trade.quantity == self.quantity else _settle(self.average * trade.quantity)
        return Position(self.quantity - trade.quantity, self.cost - cost_out, self.realized + trade.value - cost_out)

    def split(self, event: Split) -> "Position":
        if not self.quantity:
            return self
        exact = self.quantity * event.ratio
        whole = exact.numerator // exact.denominator
        if exact == whole:
            return Position(whole, self.cost, self.realized)
        # The leftover fraction is auctioned by the exchange and paid in cash.
        cost_out = _settle(self.cost * (exact - whole) / exact) if whole else self.cost
        return Position(whole, self.cost - cost_out, self.realized + event.cash_in_lieu_cents - cost_out)


@dataclass(frozen=True)
class Timeline:
    days: list[date]
    states: list[Position]

    @property
    def final(self) -> Position:
        return self.states[-1] if self.states else Position()

    def at(self, day: date) -> Position:
        index = bisect_right(self.days, day)
        return self.states[index - 1] if index else Position()


def replay(trades: Iterable[Trade], splits: Iterable[Split] = ()) -> Timeline:
    """Apply every event in order; on the same day: splits, then buys, then sells."""
    events: list[tuple[date, int, int, Trade | Split]] = [(s.ex_date, 0, 0, s) for s in splits]
    events += [(t.date, 1 if t.side is Side.BUY else 2, t.id, t) for t in trades]
    events.sort(key=lambda event: event[:3])

    position = Position()
    days: list[date] = []
    states: list[Position] = []
    for day, _, _, event in events:
        if isinstance(event, Split):
            position = position.split(event)
        elif event.side is Side.BUY:
            position = position.bought(event)
        else:
            position = position.sold(event)
        days.append(day)
        states.append(position)
    return Timeline(days, states)


def unadjust(price: Fraction, day: date, splits: Sequence[Split]) -> Fraction:
    """Turn a split-adjusted price back into the price traded on `day`."""
    for split in splits:
        if split.ex_date > day:
            price *= split.ratio
    return price


def cash_in_lieu(trades: Sequence[Trade], splits: Sequence[Split]) -> list[tuple[date, int]]:
    """The cash really received for fractions: only events that left one while shares were held."""
    if not any(split.cash_in_lieu_cents for split in splits):
        return []
    timeline = replay(trades, splits)
    received = []
    for split in splits:
        if split.cash_in_lieu_cents:
            held = timeline.at(split.ex_date - timedelta(days=1)).quantity
            if (held * split.ratio).denominator != 1:
                received.append((split.ex_date, split.cash_in_lieu_cents))
    return received
