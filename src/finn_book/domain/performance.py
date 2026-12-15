"""Valuation and time-weighted return."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from functools import cached_property

from finn_book.domain.positions import CENTS_PER_E6, Side, Split, Timeline, Trade, replay

Series = list[tuple[date, float]]


@dataclass(frozen=True)
class Holding:
    trades: Sequence[Trade]
    splits: Sequence[Split]
    prices: Mapping[date, int]

    @cached_property
    def timeline(self) -> Timeline:
        return replay(self.trades, self.splits)

    @cached_property
    def _marks(self) -> tuple[list[date], list[int]]:
        # A recorded close wins over a trade on the same day; a trade wins over an older close.
        marks = {t.date: t.price_e6 for t in sorted(self.trades, key=lambda t: (t.date, t.id))}
        marks.update(self.prices)
        days = sorted(marks)
        return days, [marks[day] for day in days]

    def marked_on(self, day: date) -> date | None:
        days = self._marks[0]
        index = bisect_right(days, day)
        return days[index - 1] if index else None

    def mark(self, day: date) -> Fraction:
        """Latest known price, expressed in shares as they exist on `day`."""
        days, values = self._marks
        index = bisect_right(days, day)
        if not index:
            return Fraction(0)
        price = Fraction(values[index - 1])
        for split in self.splits:
            if days[index - 1] < split.ex_date <= day:
                price /= split.ratio
        return price

    def value(self, day: date) -> Fraction:
        quantity = self.timeline.at(day).quantity
        return quantity * self.mark(day) * CENTS_PER_E6 if quantity else Fraction(0)

    def value_before_buys(self, day: date) -> Fraction:
        """What the shares held overnight were worth when that day's purchases were made."""
        held = Fraction(self.timeline.at(day - timedelta(days=1)).quantity)
        if not held:
            return held
        for split in self.splits:
            if split.ex_date == day:
                held *= split.ratio
        buys = [t for t in self.trades if t.date == day and t.side is Side.BUY]
        if buys:
            price = Fraction(sum(t.quantity * t.price_e6 for t in buys), sum(t.quantity for t in buys))
        else:
            price = self.mark(day)
        return held * price * CENTS_PER_E6

    def flows(self) -> tuple[dict[date, Fraction], dict[date, Fraction]]:
        money_in: dict[date, Fraction] = defaultdict(Fraction)
        money_out: dict[date, Fraction] = defaultdict(Fraction)
        for trade in self.trades:
            (money_in if trade.side is Side.BUY else money_out)[trade.date] += trade.value
        for split in self.splits:
            if split.cash_in_lieu_cents:
                held = self.timeline.at(split.ex_date - timedelta(days=1)).quantity
                if (held * split.ratio).denominator != 1:
                    money_out[split.ex_date] += split.cash_in_lieu_cents
        return money_in, money_out


def time_weighted_index(holdings: Sequence[Holding]) -> Series:
    """Growth of 1 real, unaffected by the size and timing of contributions.

    A day with purchases is two periods, so new money never dilutes the gain already made:
    up to the purchase, (held shares at the purchase price) / (previous close), and after it,
    (close + sells) / (held shares at the purchase price + buys).
    """
    money_in: dict[date, Fraction] = defaultdict(Fraction)
    money_out: dict[date, Fraction] = defaultdict(Fraction)
    for holding in holdings:
        for total, part in zip((money_in, money_out), holding.flows(), strict=True):
            for day, amount in part.items():
                total[day] += amount
    if not money_in:
        return []

    start = min(money_in)
    days = set(money_in) | set(money_out)
    for holding in holdings:
        days.update(holding.prices)
        days.update(split.ex_date for split in holding.splits)

    series: Series = []
    index, previous = 1.0, Fraction(0)
    for day in sorted(d for d in days if d >= start):
        value = sum((holding.value(day) for holding in holdings), Fraction(0))
        base = previous
        bought = money_in.get(day)
        if bought and previous:
            before = sum((holding.value_before_buys(day) for holding in holdings), Fraction(0))
            index *= float(before / previous)
            base = before
        base += bought or 0
        if base:
            index *= float((value + money_out.get(day, 0)) / base)
        series.append((day, index))
        previous = value
    return series


def rebase(series: Series, start: date | None) -> Series:
    """Percent change since the last point at or before `start`."""
    if not series:
        return []
    if start is None or start < series[0][0]:
        # An index starts at 1 before its first day, so that day's own return still counts.
        return [(day, (value - 1) * 100) for day, value in series]
    days = [day for day, _ in series]
    base = series[bisect_right(days, start) - 1][1]
    points = [(start, 0.0)]
    for day, value in series[bisect_left(days, start) :]:
        if day > start:
            points.append((day, (value / base - 1) * 100 if base else 0.0))
    return points


def adjusted_series(prices: Mapping[date, int], splits: Sequence[Split]) -> Series:
    """Prices in today's shares, for charts that must not jump on a split."""
    series: Series = []
    for day, price in sorted(prices.items()):
        value = Fraction(price)
        for split in splits:
            if split.ex_date > day:
                value /= split.ratio
        series.append((day, float(value)))
    return series
