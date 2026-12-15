import socket
import uuid
from datetime import date, timedelta
from fractions import Fraction

import pytest

from finn_book.db.engine import Database
from finn_book.domain import dates
from finn_book.domain.errors import ConflictError, NotFoundError, ValidationError
from finn_book.domain.positions import Side, Split
from finn_book.market.base import QuoteError, Quotes
from finn_book.services import assets, backup, categories, demo, entries, portfolio, prices, reports, trades
from finn_book.services.categories import Kind
from finn_book.services.common import Ref

DAY = date(2026, 3, 10)


def rid():
    return str(uuid.uuid4())


def category(db, kind=Kind.EXPENSE, index=0):
    return categories.list_categories(db, kind)[index]


def entry(db, cents=1000, kind=Kind.EXPENSE, **changes):
    values = {"date": DAY, "amount_cents": cents, "settled": True, "fixed": False, "description": ""}
    return entries.EntryInput(category(db, kind).id, **(values | changes))


def save(db, data, request=None):
    return entries.create_entry(db, db.state().epoch, request or rid(), data)


def trade(db, ticker="PETR4", side=Side.BUY, qty=100, price=10, day=DAY):
    data = trades.TradeInput(ticker, day, side, qty, round(price * 1_000_000))
    return trades.create_trade(db, db.state().epoch, rid(), data)


def asset_id(db, ticker):
    return next(a.id for a in assets.list_assets(db) if a.ticker == ticker)


def test_c3_save_reopen_save_keeps_both(db):
    save(db, entry(db, description="A"))
    again = Database.open(db.path)
    save(again, entry(again, description="B"))
    assert {e.description for e in entries.list_entries(again)} == {"A", "B"}


def test_c4_two_tabs_cannot_overwrite_each_other(db):
    save(db, entry(db))
    seen = entries.list_entries(db)[0].ref
    entries.update_entry(db, seen, entry(db, 2000))
    with pytest.raises(ConflictError):
        entries.update_entry(db, seen, entry(db, 3000))
    with pytest.raises(ConflictError):
        entries.delete_entry(db, seen)
    with pytest.raises(ConflictError):
        entries.set_settled(db, seen, False)
    assert entries.list_entries(db)[0].amount_cents == 2000


def test_double_submit_is_idempotent(db):
    request, data = rid(), entry(db)
    assert save(db, data, request) == save(db, data, request)
    assert len(entries.list_entries(db)) == 1
    with pytest.raises(ConflictError):
        save(db, entry(db, 9999), request)


def test_entry_edit_toggle_delete(db):
    save(db, entry(db))
    entries.update_entry(db, entries.list_entries(db)[0].ref, entry(db, 555, Kind.INCOME, description=" troco "))
    row = entries.list_entries(db)[0]
    assert (row.kind, row.amount_cents, row.description) == (Kind.INCOME, 555, "troco")
    entries.set_settled(db, row.ref, False)
    row = entries.list_entries(db)[0]
    assert not row.settled
    entries.delete_entry(db, row.ref)
    entries.delete_entry(db, row.ref)
    assert entries.list_entries(db) == []
    with pytest.raises(NotFoundError):
        entries.update_entry(db, row.ref, entry(db))


def test_h5_fixed_is_saved_and_filterable(db):
    save(db, entry(db, fixed=True))
    save(db, entry(db, fixed=False))
    found = entries.list_entries(db, entries.EntryFilter(fixed=True))
    assert [e.fixed for e in found] == [True]


@pytest.mark.parametrize(
    "change",
    [
        {"amount_cents": 0},
        {"amount_cents": -500},
        {"amount_cents": 1.5},
        {"date": date(1800, 1, 1)},
        {"description": "x" * 201},
        {"description": "a\x00b"},
    ],
)
def test_invalid_entries_are_rejected(db, change):
    with pytest.raises(ValidationError):
        save(db, entry(db, **change))


def test_h8_category_is_required_and_description_stays_empty(db):
    for bad in (None, 999):
        data = entries.EntryInput(bad, DAY, 100, True, False)
        with pytest.raises(ValidationError):
            save(db, data)
    save(db, entry(db))
    assert entries.list_entries(db)[0].description == ""
    row = entries.list_entries(db)[0]
    with pytest.raises(ValidationError):
        entries.update_entry(db, row.ref, entries.EntryInput(999, DAY, 100, True, False))


def test_malformed_references_and_requests(db):
    for bad in (None, {}, {"epoch": "x", "id": "a", "version": 1}):
        with pytest.raises(ValidationError):
            Ref.from_data(bad)
    with pytest.raises(ValidationError):
        save(db, entry(db), "not-a-uuid")


def test_c5_category_survives_reads_and_reopen(db, epoch):
    categories.add_category(db, epoch, Kind.EXPENSE, "Educação")
    for database in (db, Database.open(db.path)):
        assert "Educação" in {c.name for c in categories.list_categories(database)}


def test_h6_removing_does_not_re_add(db, epoch):
    categories.add_category(db, epoch, Kind.EXPENSE, "Nova")
    new = next(c for c in categories.list_categories(db) if c.name == "Nova")
    categories.delete_category(db, new.ref)
    categories.delete_category(db, new.ref)
    assert "Nova" not in {c.name for c in categories.list_categories(db)}


def test_h7_no_income_category_still_works(db):
    for c in categories.list_categories(db, Kind.INCOME):
        categories.delete_category(db, c.ref)
    again = Database.open(db.path)
    assert categories.list_categories(again, Kind.INCOME) == []
    assert reports.build_report(again, entries.EntryFilter()).months == []


def test_h9_same_name_in_both_kinds_does_not_leak(db, epoch):
    expense = categories.add_category(db, epoch, Kind.EXPENSE, "Investimentos")
    income = next(c.id for c in categories.list_categories(db, Kind.INCOME) if c.name == "Investimentos")
    save(db, entries.EntryInput(income, DAY, 100, True, False))
    save(db, entries.EntryInput(expense, DAY, 999, True, False))
    report = reports.build_report(db, entries.EntryFilter(category_ids=(income,)))
    assert (report.selected.income, report.selected.expense) == (100, 0)


def test_category_rules(db, epoch):
    for name in ("saúde", "SAÚDE", "Saúde"):
        with pytest.raises(ConflictError):
            categories.add_category(db, epoch, Kind.EXPENSE, name)
    with pytest.raises(ValidationError):
        categories.add_category(db, epoch, Kind.EXPENSE, "  ")
    used = category(db)
    save(db, entry(db))
    with pytest.raises(ConflictError):
        categories.delete_category(db, used.ref)
    categories.rename_category(db, used.ref, "Comida")
    assert entries.list_entries(db)[0].category == "Comida"
    with pytest.raises(ConflictError):
        categories.rename_category(db, used.ref, "Stale")


def test_report_totals_and_filters(db):
    save(db, entry(db, 10_000, Kind.INCOME))
    save(db, entry(db, 3_000, Kind.INCOME, settled=False, date=date(2025, 3, 1)))
    save(db, entry(db, 4_000))
    save(db, entry(db, 500, settled=False))
    report = reports.build_report(db, entries.EntryFilter())
    total = report.overall
    assert (total.balance, total.income_pending, total.expense_pending, total.projected) == (6000, 3000, 500, 8500)
    # H4: the same month of two years must not merge
    assert [m for m, income, out in report.months if income or out] == [date(2025, 3, 1), date(2026, 3, 1)]
    assert len(report.months) == 13  # B13: empty months in between are shown
    assert len(entries.list_entries(db, entries.EntryFilter(kind=Kind.INCOME, settled=False))) == 1


def test_h11_start_and_render_never_touch_the_network(db, monkeypatch):
    def no_network(*_args, **_kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    demo.load_demo(db)
    again = Database.open(db.path)
    assert portfolio.build_portfolio(again).value > 0


def test_h15_sold_out(db):
    trade(db)
    trade(db, side=Side.SELL, price=12, day=DAY + timedelta(days=1))
    result = portfolio.build_portfolio(db)
    assert (result.value, result.realized, result.open_positions) == (0, 20_000, [])


def test_h16_exact_tickers(db):
    trade(db, "SANB11", qty=5)
    trade(db, "SANB1", qty=7)
    assert {p.ticker: p.quantity for p in portfolio.build_portfolio(db).positions} == {"SANB11": 5, "SANB1": 7}


def test_h16_empty_portfolio(db):
    result = portfolio.build_portfolio(db, "1y")
    assert (result.value, result.positions, result.returns) == (0, [], [])
    assert portfolio.market_value(db) == 0


@pytest.mark.parametrize("ticker", ["", "PETR", "IBOV", "PETR4|.*", "../x1", None])
def test_invalid_tickers(db, ticker):
    with pytest.raises(ValidationError):
        trade(db, ticker)
    assert trades.list_trades(db) == []


def test_invalid_trades(db):
    for change in ({"day": dates.today() + timedelta(days=1)}, {"qty": 0}, {"price": 0}):
        with pytest.raises(ValidationError):
            trade(db, **change)


def test_every_trade_change_rejects_oversell(db):
    trade(db)
    trade(db, side=Side.SELL, qty=60, day=DAY + timedelta(days=1))
    sell, buy = trades.list_trades(db)
    with pytest.raises(ValidationError):
        trade(db, side=Side.SELL, qty=41, day=DAY + timedelta(days=2))
    with pytest.raises(ValidationError):
        trade(db, "VALE3", Side.SELL, 1)
    with pytest.raises(ValidationError):
        trades.delete_trade(db, buy.ref)
    for ticker, qty in (("PETR4", 59), ("VALE3", 100)):
        with pytest.raises(ValidationError):
            trades.update_trade(db, buy.ref, trades.TradeInput(ticker, DAY, Side.BUY, qty, 10_000_000))
    assert trades.list_trades(db) == [sell, buy]
    assert "VALE3" not in {a.ticker for a in assets.list_assets(db)}


def test_trade_edit_delete_and_double_submit(db, epoch):
    request = rid()
    data = trades.TradeInput("petr4", DAY, Side.BUY, 10, 10_000_000)
    assert trades.create_trade(db, epoch, request, data) == trades.create_trade(db, epoch, request, data)
    with pytest.raises(ConflictError):
        trades.create_trade(db, epoch, request, trades.TradeInput("VALE3", DAY, Side.BUY, 1, 1))
    trades.update_trade(db, trades.list_trades(db)[0].ref, trades.TradeInput("PETR4", DAY, Side.BUY, 20, 1_000_000))
    row = trades.list_trades(db)[0]
    assert (row.quantity, row.value) == (20, 2000)
    trades.delete_trade(db, row.ref)
    trades.delete_trade(db, row.ref)
    assert trades.list_trades(db) == []


def test_manual_prices(db, epoch):
    trade(db)
    asset = asset_id(db, "PETR4")
    prices.set_price(db, epoch, asset, DAY, 12_000_000)
    prices.set_price(db, epoch, asset, DAY, 12_000_000)
    assert [p.close_e6 for p in prices.list_prices(db, asset)] == [12_000_000]
    assert portfolio.market_value(db) == 120_000
    prices.delete_price(db, epoch, asset, DAY, 12_000_000)
    assert prices.list_prices(db, None) == []
    for args in ((None, DAY, 1), (asset, dates.today() + timedelta(days=1), 1), (asset, DAY, 0)):
        with pytest.raises(ValidationError):
            prices.set_price(db, epoch, *args)


def test_manual_splits(db, epoch):
    trade(db)
    asset = asset_id(db, "PETR4")
    when = DAY + timedelta(days=5)
    prices.add_split(db, epoch, asset, when, 2, 1)
    trade(db, side=Side.SELL, qty=200, day=when)
    with pytest.raises(ValidationError):
        prices.delete_split(db, epoch, asset, when, (2, 1, 0, None))
    assert len(prices.list_splits(db)) == 1
    bad = [
        (asset, when, 3, 1),
        (asset, DAY, 1, 1),
        (asset_id(db, "IBOV"), DAY, 2, 1),
        (asset, DAY, 0, 1),
        (asset, DAY, 2, 1, -1),
    ]
    for args in bad:
        with pytest.raises(ValidationError):
            prices.add_split(db, epoch, *args)


class Fake:
    name = "fake"

    def __init__(self, closes=None, splits=(), error=None):
        self.closes, self.splits, self.error = closes or [], list(splits), error

    def fetch(self, ticker, *, is_index, start, end):
        if self.error:
            raise self.error
        if is_index:
            return Quotes([(DAY, Fraction(130_000))], [])
        return Quotes([(d, Fraction(v)) for d, v in self.closes], self.splits)


def d(offset):
    return DAY + timedelta(days=offset)


def test_h13_refresh_stores_prices_as_traded(db):
    trade(db, price=2)
    provider = Fake([(d(0), 20), (d(3), 20)], [Split(d(2), 1, 10)])
    assert all(not r.error for r in prices.refresh_quotes(db, provider))
    stored = {p.date: p.close_e6 for p in prices.list_prices(db, asset_id(db, "PETR4"))}
    assert stored == {d(0): 2_000_000, d(3): 20_000_000}
    result = portfolio.build_portfolio(db)
    assert (result.positions[0].quantity, result.value) == (10, 20_000)
    assert result.returns[-1][1] == pytest.approx(0)


def test_refresh_keeps_manual_prices_and_is_repeatable(db, epoch):
    trade(db)
    asset = asset_id(db, "PETR4")
    prices.set_price(db, epoch, asset, d(1), 99_000_000)
    for _ in range(2):
        prices.refresh_quotes(db, Fake([(d(0), 10), (d(1), 11)]))
    assert {p.date: p.close_e6 for p in prices.list_prices(db, asset)} == {d(0): 10_000_000, d(1): 99_000_000}


def test_refresh_keeps_a_manual_split_on_the_same_day(db, epoch):
    trade(db)
    prices.add_split(db, epoch, asset_id(db, "PETR4"), d(3), 2, 1)
    prices.refresh_quotes(db, Fake([(d(0), 5)], [Split(d(3), 2, 1)]))
    assert [(s.ex_date, s.source) for s in prices.list_splits(db)] == [(d(3), "manual")]


@pytest.mark.parametrize(
    "provider",
    [
        Fake(),
        Fake(error=QuoteError("offline")),
        Fake(error=RuntimeError("boom")),
        Fake([(d(0), 10)]),
        Fake([(d(0), -1)], [Split(d(2), 2, 1)]),
        Fake([(d(0), 10)], [Split(d(2), 2, 1), Split(d(8), 1, 1000)]),
    ],
    ids=["empty", "offline", "crash", "split-vanished", "bad-price", "would-oversell"],
)
def test_h11_failed_refresh_changes_nothing(db, provider):
    trade(db)
    prices.refresh_quotes(db, Fake([(d(0), 5)], [Split(d(2), 2, 1)]))
    trade(db, side=Side.SELL, qty=200, day=d(9))
    asset = asset_id(db, "PETR4")
    before = (prices.list_prices(db, asset), prices.list_splits(db))
    results = prices.refresh_quotes(db, provider)
    assert next(r for r in results if r.ticker == "PETR4").error
    assert (prices.list_prices(db, asset), prices.list_splits(db)) == before


def test_refresh_without_trades_fetches_nothing(db):
    assert prices.refresh_quotes(db, Fake(error=AssertionError())) == []


def test_restore_invalidates_references(db, tmp_path):
    save(db, entry(db))
    content = backup.backup_bytes(db)
    seen = entries.list_entries(db)[0].ref
    backup.restore(db, content, tmp_path)
    with pytest.raises(ConflictError):
        entries.update_entry(db, seen, entry(db, 7))


def test_refresh_removes_float_noise(db):
    trade(db)
    prices.refresh_quotes(db, Fake([(d(0), Fraction("47.400002"))]))
    assert [p.close_e6 for p in prices.list_prices(db, asset_id(db, "PETR4"))] == [47_400_000]
