from datetime import date
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finn_book.domain.errors import ValidationError
from finn_book.domain.positions import Side, Split, Trade, replay, unadjust


def d(day, month=1):
    return date(2024, month, day)


def buy(i, when, qty, price):
    return Trade(i, when, Side.BUY, qty, round(price * 1_000_000))


def sell(i, when, qty, price):
    return Trade(i, when, Side.SELL, qty, round(price * 1_000_000))


def test_average_cost_and_realized():
    p = replay([buy(1, d(1), 100, 10), buy(2, d(2), 100, 20), sell(3, d(3), 50, 30)]).final
    assert (p.quantity, p.cost, p.realized) == (150, 225_000, 75_000)
    assert p.average == 1_500


def test_h15_sold_out_has_no_division_by_zero():
    p = replay([buy(1, d(1), 100, 10), sell(2, d(2), 100, 12)]).final
    assert (p.quantity, p.cost, p.realized, p.average) == (0, 0, 20_000, 0)


def test_empty():
    assert replay([]).final.quantity == 0


def test_oversell_including_backdated_is_rejected():
    with pytest.raises(ValidationError):
        replay([buy(1, d(5), 100, 10), sell(2, d(4), 1, 10)])


def test_same_day_buys_run_before_sells():
    assert replay([sell(1, d(1), 10, 11), buy(2, d(1), 10, 10)]).final.realized == 1_000


def test_split_multiplies_quantity_and_keeps_cost():
    p = replay([buy(1, d(1), 100, 10)], [Split(d(2), 2, 1)]).final
    assert (p.quantity, p.cost, p.realized) == (200, 100_000, 0)


def test_reverse_split_floors_fraction_and_realizes_it():
    p = replay([buy(1, d(1), 105, 2)], [Split(d(2), 1, 10, cash_in_lieu_cents=1_200)]).final
    assert (p.quantity, p.cost, p.realized) == (10, 20_000, 200)


def test_trade_on_ex_date_is_in_new_shares():
    p = replay([buy(1, d(1), 100, 10), buy(2, d(2), 10, 5)], [Split(d(2), 2, 1)]).final
    assert p.quantity == 210


def test_split_while_flat_is_harmless():
    assert replay([buy(1, d(3), 7, 10)], [Split(d(1), 1, 10)]).final.quantity == 7


def test_state_at_date():
    t = replay([buy(1, d(2), 10, 1), buy(2, d(4), 5, 1)])
    assert [t.at(d(n)).quantity for n in (1, 2, 3, 4, 5)] == [0, 10, 10, 15, 15]


def test_unadjust_restores_prices_as_traded():
    splits = [Split(d(10), 1, 10), Split(d(20), 2, 1)]
    assert unadjust(Fraction(50), d(25), splits) == 50
    assert unadjust(Fraction(50), d(20), splits) == 50
    assert unadjust(Fraction(50), d(15), splits) == 100
    assert unadjust(Fraction(50), d(9), splits) == 10


@given(st.lists(st.tuples(st.integers(1, 1000), st.integers(1, 10_000_000)), min_size=1, max_size=12))
def test_money_is_conserved(buys):
    trades = [Trade(i, d(1), Side.BUY, q, p) for i, (q, p) in enumerate(buys)]
    qty = sum(q for q, _ in buys)
    out = Trade(99, d(2), Side.SELL, qty, 5_000_000)
    final = replay([*trades, out]).final
    assert final.cost == 0
    assert final.realized == out.value - sum(t.value for t in trades)
