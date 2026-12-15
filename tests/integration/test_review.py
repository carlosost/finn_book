"""Regressions from the independent review of the rebuilt app (R1..R18)."""

import sqlite3
import time
import uuid
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

import pytest
from webkit import Client

from finn_book import __main__ as cli
from finn_book.config import Settings
from finn_book.db import engine
from finn_book.db.engine import Database
from finn_book.domain import dates, money
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.domain.performance import Holding, time_weighted_index
from finn_book.domain.positions import Side, Split, Trade, replay
from finn_book.market.base import QuoteError, Quotes
from finn_book.services import assets, backup, categories, demo, entries, portfolio, prices, reports, trades
from finn_book.web.app import create_app

DAY = date(2026, 3, 10)


def d(n):
    return DAY + timedelta(days=n)


def buy(db, ticker="PETR4", qty=100, price=10, day=DAY, side=Side.BUY):
    data = trades.TradeInput(ticker, day, side, qty, round(price * 1_000_000))
    return trades.create_trade(db, db.state().epoch, str(uuid.uuid4()), data)


def asset(db, ticker="PETR4"):
    return next(a.id for a in assets.list_assets(db) if a.ticker == ticker)


def raw(path, sql, params=()):
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(sql, params)
        conn.commit()


class Fake:
    name = "fake"

    def __init__(self, closes, splits=()):
        self.closes, self.splits = closes, list(splits)

    def fetch(self, ticker, *, is_index, start, end):
        if is_index:
            return Quotes([(DAY, Fraction(100_000))], [])
        return Quotes([(day, Fraction(v)) for day, v in self.closes], self.splits)


@pytest.mark.parametrize("output", ["market-epoch.data", "category-epoch.data"])
def test_r01_poll_cannot_refresh_the_epoch_a_form_writes_with(db, output):
    client = Client(create_app(Settings(data_dir=db.path.parent), db))
    for dep in client.deps:
        if any(i["id"] == "changed" for i in dep["inputs"]):
            assert output not in dep["output"]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE trade SET quantity = 150 WHERE side = 'sell'",
        "UPDATE trade SET date = '0000-01-01'",
        "UPDATE category SET name = X'FFFE'",
        "UPDATE category SET name = CAST(X'FFFE' AS TEXT)",
        "UPDATE category SET version = 'abc'",
        "UPDATE meta SET revision = 9223372036854775800",
        "UPDATE sqlite_sequence SET seq = 9223372036854775807",
    ],
)
def test_r02_restore_refuses_content_that_breaks_the_app(db, tmp_path, sql):
    buy(db)
    buy(db, side=Side.SELL, qty=10, day=d(1))
    bad = tmp_path / "bad.db"
    bad.write_bytes(backup.backup_bytes(db))
    raw(bad, sql)
    before = db.state()
    with pytest.raises(DomainError):
        backup.restore(db, bad.read_bytes(), tmp_path / "b")
    assert db.state() == before


def test_r02_mutated_files_only_ever_raise_domain_errors(db, tmp_path):
    import random

    good = backup.backup_bytes(db)
    rng = random.Random(7)  # noqa: S311
    for _ in range(300):
        data = bytearray(good)
        for _ in range(rng.randint(1, 20)):
            data[rng.randrange(100, len(data))] = rng.randrange(256)
        try:
            backup.restore(db, bytes(data), tmp_path / "b")
        except DomainError:
            continue


@pytest.mark.parametrize(
    ("value", "ratio"),
    [
        (0.0001, (1, 10000)),
        (1 / 3000, (1, 3000)),
        (1 / 1500, (1, 1500)),
        (1.0004, (2501, 2500)),
        (0.333333, (1, 3)),
        (1.05, (21, 20)),
        (0.1, (1, 10)),
        (2.0, (2, 1)),
        (1.5, (3, 2)),
        (1 / 11, (1, 11)),
    ],
)
def test_r03_split_ratios(value, ratio):
    from finn_book.market.yahoo import split_ratio

    assert split_ratio(value) == Fraction(*ratio)


def test_r03_unrepresentable_ratio_is_an_error():
    from finn_book.market.yahoo import split_ratio

    with pytest.raises(QuoteError):
        split_ratio(1e-7)


@pytest.mark.parametrize("offset", [-2, 2])
def test_r04_manual_split_on_another_day_is_refused(db, epoch, offset):
    buy(db)
    prices.add_split(db, epoch, asset(db), d(5 + offset), 2, 1)
    result = prices.refresh_quotes(db, Fake([(d(0), 5), (d(6), 5)], [Split(d(5), 2, 1)]))
    assert next(r for r in result if r.ticker == "PETR4").error
    assert portfolio.market_value(db) == 100_000


def test_r04_corrected_ratio_is_refused(db):
    buy(db)
    prices.refresh_quotes(db, Fake([(d(0), 5)], [Split(d(5), 2, 1)]))
    result = prices.refresh_quotes(db, Fake([(d(0), 4)], [Split(d(5), 3, 1)]))
    assert next(r for r in result if r.ticker == "PETR4").error


def test_r04_manual_duplicate_of_imported_event_is_refused(db):
    buy(db)
    prices.refresh_quotes(db, Fake([(d(0), 5)], [Split(d(5), 2, 1)]))
    with pytest.raises(ValidationError):
        prices.add_split(db, db.state().epoch, asset(db), d(6), 2, 1)


def t(i, day, side, qty, price):
    return Trade(i, d(day), side, qty, round(price * 1_000_000))


def test_r05_reinvested_sale_is_not_new_capital():
    a = Holding([t(1, 0, Side.BUY, 100, 10), t(2, 1, Side.SELL, 100, 12)], [], {d(0): 10_000_000, d(1): 12_000_000})
    b = Holding([t(3, 1, Side.BUY, 100, 12)], [], {d(1): 13_200_000})
    assert time_weighted_index([a, b])[-1][1] == pytest.approx(1.32)


def test_r05_sale_below_the_close_is_counted_at_the_sale_price():
    a = Holding([t(1, 0, Side.BUY, 100, 10), t(2, 1, Side.SELL, 100, 11)], [], {d(0): 10_000_000, d(1): 12_000_000})
    b = Holding([t(3, 1, Side.BUY, 100, 11)], [], {d(1): 11_000_000})
    assert time_weighted_index([a, b])[-1][1] == pytest.approx(1.1)


def test_r05_day_trade_still_has_a_return():
    h = Holding([t(1, 0, Side.BUY, 100, 10), t(2, 0, Side.SELL, 100, 11)], [], {})
    assert time_weighted_index([h])[-1][1] == pytest.approx(1.1)


def test_r05_fraction_without_cash_is_not_a_total_loss():
    h = Holding([t(1, 0, Side.BUY, 5, 2)], [Split(d(1), 1, 10)], {d(0): 2_000_000, d(1): 20_000_000})
    assert time_weighted_index([h])[-1][1] == pytest.approx(1.0)


def test_r06_existing_empty_file_is_refused(tmp_path):
    path = tmp_path / "finn_book.db"
    path.touch()
    with pytest.raises(DomainError):
        Database.open(path)
    assert path.stat().st_size == 0


def test_r06_damaged_page_is_refused_on_open(db):
    with closing(sqlite3.connect(db.path)) as conn:
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'price'").fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    content = bytearray(db.path.read_bytes())
    content[(root - 1) * size : root * size] = b"\xff" * size
    db.path.write_bytes(content)
    with pytest.raises(DomainError):
        Database.open(db.path)


def test_r06_cli_restores_over_a_damaged_file_and_keeps_it(db, capsys):
    good = db.path.parent / "good.db"
    good.write_bytes(backup.backup_bytes(db))
    db.path.write_bytes(b"garbage" * 1000)
    where = ["--data-dir", str(db.path.parent)]
    with pytest.raises(SystemExit):
        cli.main([*where, "backup"])
    assert "Erro" in capsys.readouterr().err
    cli.main([*where, "restore", str(good), "--yes"])
    assert len(categories.list_categories(Database.open(db.path))) == 8
    assert any(p.read_bytes() == b"garbage" * 1000 for p in (db.path.parent / "backups").iterdir())


def test_r06_recovery_validates_before_moving_anything(db, tmp_path):
    db.path.write_bytes(b"garbage" * 1000)
    with pytest.raises(DomainError):
        backup.recover(db.path, b"also garbage", tmp_path / "b")
    assert db.path.read_bytes() == b"garbage" * 1000


def test_r07_stale_price_delete_is_refused(db, epoch):
    buy(db)
    prices.set_price(db, epoch, asset(db), DAY, 12_000_000)
    with pytest.raises(ConflictError):
        prices.delete_price(db, epoch, asset(db), DAY, 10_000_000)


def test_r07_manual_price_is_not_overwritten_silently(db, epoch):
    buy(db)
    prices.set_price(db, epoch, asset(db), DAY, 10_000_000)
    with pytest.raises(ConflictError):
        prices.set_price(db, epoch, asset(db), DAY, 12_000_000)


def test_r07_stale_split_delete_is_refused(db, epoch):
    buy(db)
    prices.add_split(db, epoch, asset(db), d(1), 3, 1)
    with pytest.raises(ConflictError):
        prices.delete_split(db, epoch, asset(db), d(1), (2, 1, 0, None))


def test_r08_copy_gives_up_when_the_file_is_held(db, tmp_path, monkeypatch):
    source = tmp_path / "source.db"
    source.write_bytes(backup.backup_bytes(db))
    monkeypatch.setattr(engine, "COPY_DEADLINE", 0.5)
    with closing(sqlite3.connect(db.path, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM meta").fetchall()
        began = time.monotonic()
        with pytest.raises(ConflictError):
            engine.copy_database(source, db.path)
        assert time.monotonic() - began < 8


def test_r09_second_restore_click_is_refused(db, epoch, tmp_path):
    content = backup.backup_bytes(db)
    backup.restore(db, content, tmp_path, epoch)
    with pytest.raises(ConflictError):
        backup.restore(db, content, tmp_path, epoch)


def test_r09_toggle_twice_is_not_a_conflict(db, epoch):
    category = categories.list_categories(db)[0]
    entries.create_entry(db, epoch, str(uuid.uuid4()), entries.EntryInput(category.id, DAY, 100, True, False))
    ref = entries.list_entries(db)[0].ref
    entries.set_settled(db, ref, False)
    entries.set_settled(db, ref, False)
    assert not entries.list_entries(db)[0].settled


def test_r10_benchmark_must_cover_the_window(db):
    demo.load_demo(db)
    buy(db, day=date(2026, 12, 1))
    assert portfolio.build_portfolio(db).benchmark == []


def test_r11_old_prices_can_be_listed_by_asset(db, epoch):
    demo.load_demo(db)
    client = Client(create_app(Settings(data_dir=db.path.parent), db))
    chosen = str(asset(db, "TTEN3"))
    values = {"changed.data": db.state().token, "price-filter.value": chosen}
    rows = client.updates(client.fire("changed.data", "price-grid.rowData", values))["price-grid.rowData"]
    assert {r["ticker"] for r in rows} == {"TTEN3"}


def test_r12_cli_restore_has_no_size_limit(db, tmp_path, monkeypatch):
    content = backup.backup_bytes(db)
    monkeypatch.setattr(backup, "MAX_BYTES", 10)
    backup.restore(db, content, tmp_path, max_bytes=None)


def test_r13_leftover_split_blocks_demo(db, epoch):
    buy(db, "WEGE3", day=date(2022, 9, 1))
    prices.add_split(db, epoch, asset(db, "WEGE3"), date(2022, 10, 1), 2, 1)
    trades.delete_trade(db, trades.list_trades(db)[0].ref)
    with pytest.raises(ConflictError):
        demo.load_demo(db)


def test_r14_extreme_percent():
    assert money.format_percent(1e30).endswith("%")


def test_r14_totals_do_not_overflow(db):
    raw(
        db.path,
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 93000) "
        "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
        "SELECT 1, '2026-01-01', 99999999999999, 1, 0, '', 'r' || i, 1 FROM n",
    )
    assert reports.overall_totals(db).income == 93000 * 99_999_999_999_999


def test_r14_long_history_replays_quickly():
    history = []
    for i in range(4000):
        history += [
            t(2 * i, i // 10, Side.BUY, 7 + i % 13, 10 + i % 17),
            t(2 * i + 1, i // 10, Side.SELL, 3 + i % 5, 12),
        ]
    began = time.monotonic()
    replay(history)
    assert time.monotonic() - began < 1.0


def test_r15_today_is_not_a_close_before_the_session_ends():
    during = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)  # 12:00 in São Paulo
    after = datetime(2026, 12, 15, 22, 30, tzinfo=UTC)
    assert dates.last_closed_day(during) == date(2026, 12, 14)
    assert dates.last_closed_day(after) == date(2026, 12, 15)


def test_r16_empty_host_is_loopback(monkeypatch):
    monkeypatch.setenv("FINN_HOST", "")
    assert Settings.from_env().host == "127.0.0.1"


def test_r16_zero_cash_is_accepted_and_useless_cash_refused(db, epoch):
    assert money.parse_optional_brl("0") == 0
    assert money.parse_optional_brl("") == 0
    buy(db)
    with pytest.raises(ValidationError):
        prices.add_split(db, epoch, asset(db), d(1), 2, 1, 500)


def test_r17_category_must_match_the_kind(db, epoch):
    expense = categories.list_categories(db, categories.Kind.EXPENSE)[0]
    data = entries.EntryInput(expense.id, DAY, 100, True, False, kind=categories.Kind.INCOME)
    with pytest.raises(ValidationError):
        entries.create_entry(db, epoch, str(uuid.uuid4()), data)


def test_r18_asset_options_exist_when_the_dropdown_mounts(db):
    from finn_book.web.context import Context
    from finn_book.web.pages.investments import overview

    buy(db)
    assert "'PETR4'" in str(overview.layout(Context(Settings(data_dir=db.path.parent), db)))
