from datetime import date

import pytest

from finn_book.domain.performance import Holding, adjusted_series, rebase, time_weighted_index
from finn_book.domain.positions import Side, Split, Trade


def d(day):
    return date(2024, 1, day)


def t(i, day, side, qty, price):
    return Trade(i, d(day), side, qty, round(price * 1_000_000))


def px(**days):
    return {d(int(k[1:])): round(v * 1_000_000) for k, v in days.items()}


def final(*holdings):
    series = time_weighted_index(list(holdings))
    return series[-1][1] - 1


def test_simple_return():
    h = Holding([t(1, 1, Side.BUY, 10, 10)], [], px(d1=10, d2=12))
    assert final(h) == pytest.approx(0.20)


def test_contribution_is_not_performance():
    h = Holding([t(1, 1, Side.BUY, 10, 10), t(2, 2, Side.BUY, 1000, 11)], [], px(d1=10, d2=11, d3=11))
    assert final(h) == pytest.approx(0.10)


def test_h15_sellout_and_reentry():
    trades = [t(1, 1, Side.BUY, 10, 10), t(2, 2, Side.SELL, 10, 12), t(3, 4, Side.BUY, 5, 20)]
    h = Holding(trades, [], px(d1=10, d2=12, d3=15, d4=20, d5=22))
    assert final(h) == pytest.approx(1.2 * 1.1 - 1)


def test_h13_split_creates_no_jump():
    h = Holding([t(1, 1, Side.BUY, 100, 2)], [Split(d(3), 1, 10)], px(d1=2, d2=2, d3=20))
    assert all(value == pytest.approx(1.0) for _, value in time_weighted_index([h]))


def test_price_older_than_split_is_converted():
    h = Holding([t(1, 1, Side.BUY, 100, 2)], [Split(d(3), 1, 10)], px(d1=2, d2=2))
    assert h.value(d(4)) == 20_000
    assert h.mark(d(4)) == 20_000_000


def test_manual_price_before_later_split_stays_as_traded():
    h = Holding([t(1, 1, Side.BUY, 10, 10)], [Split(d(5), 2, 1)], px(d2=11))
    assert (h.value(d(2)), h.value(d(6))) == (11_000, 11_000)


def test_trade_price_is_the_fallback_mark():
    assert Holding([t(1, 1, Side.BUY, 10, 7)], [], {}).value(d(9)) == 7_000


def test_h12_stale_prices_still_value():
    h = Holding([t(1, 1, Side.BUY, 10, 10)], [], px(d1=11))
    assert h.value(date(2026, 12, 15)) == 11_000


def test_no_holdings():
    assert time_weighted_index([]) == []


def test_cash_in_lieu_is_not_a_loss():
    h = Holding([t(1, 1, Side.BUY, 105, 2)], [Split(d(2), 1, 10, 1000)], px(d1=2, d2=20))
    assert final(h) == pytest.approx(0)


def test_rebase_to_period_start():
    s = [(d(1), 1.0), (d(2), 2.0), (d(4), 3.0)]
    assert rebase(s, d(3)) == [(d(3), 0.0), (d(4), 50.0)]
    assert rebase(s, None)[-1] == (d(4), 200.0)
    assert rebase([], d(1)) == []


def test_adjusted_series_is_continuous():
    s = adjusted_series(px(d1=2, d3=20), [Split(d(2), 1, 10)])
    assert [v for _, v in s] == pytest.approx([20_000_000, 20_000_000])


def test_big_buy_does_not_amplify_intraday_gain():
    h = Holding([t(1, 1, Side.BUY, 10, 10), t(2, 2, Side.BUY, 1000, 10)], [], px(d1=10, d2=11))
    assert final(h) == pytest.approx(0.10)


def test_buy_in_one_asset_does_not_dilute_another():
    a = Holding([t(1, 1, Side.BUY, 10, 10)], [], px(d1=10, d2=12))
    b = Holding([t(2, 2, Side.BUY, 1000, 5)], [], px(d2=5))
    assert final(a, b) == pytest.approx(0.20)
