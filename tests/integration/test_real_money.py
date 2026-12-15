"""Audit part A: what had to be true before trusting the app with real money (A1..A8)."""

import os
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from finn_book import __main__ as cli
from finn_book import config
from finn_book.db import connection, engine, migrate
from finn_book.db.engine import Database
from finn_book.domain import dates, money
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.domain.performance import Holding, time_weighted_index
from finn_book.domain.positions import Side, Split, Trade
from finn_book.market.base import Quotes
from finn_book.services import (
    assets,
    autobackup,
    backup,
    cash,
    categories,
    demo,
    entries,
    portfolio,
    prices,
    reports,
    trades,
)

DAY = date(2026, 3, 10)
INCOME, EXPENSE = categories.Kind.INCOME, categories.Kind.EXPENSE


def d(n):
    return DAY + timedelta(days=n)


def entry(db, kind, cents, day=DAY, settled=True):
    category = categories.list_categories(db, kind)[0].id
    data = entries.EntryInput(category, day, cents, settled, False)
    return entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


def trade(db, side=Side.BUY, qty=100, price=10, day=DAY, from_cash=True):
    data = trades.TradeInput("PETR4", day, side, qty, round(price * 1_000_000), from_cash)
    return trades.create_trade(db, db.state().epoch, str(uuid.uuid4()), data)


def asset(db):
    return next(a.id for a in assets.list_assets(db) if a.ticker == "PETR4")


def net_worth(db):
    return cash.cash_position(db).balance + portfolio.market_value(db)


# A1: trades move cash


def test_a1_buying_with_own_cash_does_not_change_net_worth(db):
    entry(db, INCOME, 1_000_000)
    trade(db, qty=1000)
    assert cash.cash_position(db).balance == 0
    assert net_worth(db) == 1_000_000


def test_a1_selling_returns_the_money_with_the_gain(db):
    entry(db, INCOME, 100_000)
    trade(db)
    trade(db, Side.SELL, price=12, day=d(1))
    assert cash.cash_position(db).balance == 120_000
    assert net_worth(db) == 120_000


def test_a1_switch_off_is_for_positions_already_owned(db):
    trade(db, from_cash=False)
    assert cash.cash_position(db).balance == 0
    assert net_worth(db) == 100_000


def test_a1_switch_is_on_by_default():
    assert trades.TradeInput("PETR4", DAY, Side.BUY, 1, 1).from_cash is True


def test_a1_purchases_are_not_expenses(db):
    trade(db)
    assert reports.build_report(db, entries.EntryFilter()).selected.expense == 0


def test_a1_editing_the_switch_updates_cash(db):
    trade(db)
    seen = trades.list_trades(db)[0]
    data = trades.TradeInput("PETR4", DAY, Side.BUY, 100, 10_000_000, False)
    trades.update_trade(db, seen.ref, data)
    assert cash.cash_position(db).balance == 0


def test_a1_cash_for_fractions_reaches_the_balance(db, epoch):
    trade(db, qty=105)
    prices.add_split(db, epoch, asset(db), d(1), 1, 10, 5_000, d(1))
    assert cash.cash_position(db).balance == -105_000 + 5_000


def test_a1_demo_reference(db):
    demo.load_demo(db)
    position = cash.cash_position(db)
    assert (position.balance, position.projected) == (3_220_300, 1_020_300)
    assert net_worth(db) == 4_420_300  # 41.470 of cash flow + 629 realized + 2.104 unrealized


def _database_at_0001(tmp_path):
    path = tmp_path / "old" / "finn_book.db"
    path.parent.mkdir()
    path.touch()
    settings = Config()
    settings.set_main_option("script_location", str(migrate.MIGRATIONS))
    engine = connection.make_engine(path, foreign_keys=False)
    with engine.connect() as conn, conn.begin():
        settings.attributes["connection"] = conn
        command.upgrade(settings, "0001")
    engine.dispose()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("INSERT INTO asset (ticker, kind) VALUES ('PETR4', 'stock')")
        conn.execute(
            "INSERT INTO trade (asset_id, date, side, quantity, price_e6, request_id, version) "
            "VALUES (2, '2026-03-10', 'buy', 100, 10000000, 'old', 1)"
        )
        conn.commit()
    return path


def test_a1_migration_does_not_change_existing_balances(tmp_path):
    upgraded = Database.open(_database_at_0001(tmp_path))
    assert cash.cash_position(upgraded).balance == 0
    assert [t.from_cash for t in trades.list_trades(upgraded)] == [False]
    assert list((upgraded.path.parent / "backups").glob("*antes-da-migracao*"))


def test_a1_backup_from_previous_version_restores(db, tmp_path):
    backup.restore(db, _database_at_0001(tmp_path).read_bytes(), tmp_path / "b")
    assert [t.from_cash for t in trades.list_trades(db)] == [False]


# A2: opening balance


def test_a2_opening_balance_is_not_income(db, epoch):
    cash.set_opening(db, epoch, DAY, 2_000_000, seen=None)
    assert cash.cash_position(db).balance == 2_000_000
    assert reports.build_report(db, entries.EntryFilter()).selected.income == 0


def test_a2_the_opening_already_contains_what_came_before(db, epoch):
    entry(db, INCOME, 50_000, d(-1))
    trade(db, qty=10, day=d(-1))
    entry(db, INCOME, 7_000, DAY)
    cash.set_opening(db, epoch, DAY, 100_000, seen=None)
    assert cash.cash_position(db).balance == 107_000


def test_a2_negative_and_zero_openings(db, epoch):
    assert money.parse_signed_brl("-1.500,50") == -150_050
    assert money.parse_signed_brl("0") == 0
    for bad in ("--1", "", "1000.50", None):
        with pytest.raises(ValidationError):
            money.parse_signed_brl(bad)
    cash.set_opening(db, epoch, DAY, -5_000, seen=None)
    assert cash.cash_position(db).balance == -5_000


def test_a2_change_clear_and_stale_tab(db, epoch):
    cash.set_opening(db, epoch, DAY, 100, seen=None)
    with pytest.raises(ConflictError):
        cash.set_opening(db, epoch, DAY, 999, seen=None)
    cash.set_opening(db, epoch, DAY, 200, seen=(DAY, 100))
    assert cash.get_opening(db) == (DAY, 200)
    cash.clear_opening(db, epoch, seen=(DAY, 200))
    assert cash.get_opening(db) is None


def test_a2_opening_cannot_be_in_the_future(db, epoch):
    with pytest.raises(ValidationError):
        cash.set_opening(db, epoch, dates.today() + timedelta(days=1), 1, seen=None)


def test_a2_paying_an_old_bill_needs_the_payment_date(db, epoch):
    entry(db, EXPENSE, 5_000, d(-3), settled=False)
    cash.set_opening(db, epoch, DAY, 10_000, seen=None)
    assert cash.cash_position(db).expense_pending == 5_000
    with pytest.raises(ValidationError, match="dia do pagamento"):
        entries.set_settled(db, entries.list_entries(db)[0].ref, True)


def test_a2_demo_refuses_a_database_with_an_opening(db, epoch):
    cash.set_opening(db, epoch, DAY, 1, seen=None)
    with pytest.raises(ConflictError):
        demo.load_demo(db)


# A3: the future has not happened


def test_a3_future_entry_cannot_be_paid(db):
    tomorrow = dates.today() + timedelta(days=1)
    with pytest.raises(ValidationError, match="futura"):
        entry(db, EXPENSE, 100, tomorrow)
    entry(db, EXPENSE, 100, tomorrow, settled=False)
    with pytest.raises(ValidationError, match="futura"):
        entries.set_settled(db, entries.list_entries(db)[0].ref, True)


def test_a3_future_paid_rows_from_older_versions_count_as_pending(db):
    tomorrow = dates.today() + timedelta(days=1)
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute(
            "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
            "VALUES (4, ?, 200000, 1, 0, '', 'legacy', 1)",
            (tomorrow.isoformat(),),
        )
        conn.commit()
    position = cash.cash_position(db)
    assert (position.balance, position.expense_pending) == (0, 200_000)
    assert reports.overall_totals(db).expense_pending == 200_000
    assert reports.build_report(db, entries.EntryFilter()).selected.expense_pending == 200_000
    assert [e.settled for e in entries.list_entries(db)] == [False]
    assert len(entries.list_entries(db, entries.EntryFilter(settled=False))) == 1
    assert entries.list_entries(db, entries.EntryFilter(settled=True)) == []


# A4: same-day return


def test_a4_proceeds_of_a_ticker_bought_that_day_did_not_fund_it():
    trades_made = [
        Trade(1, d(0), Side.BUY, 100, 10_000_000),
        Trade(2, d(1), Side.BUY, 100, 11_000_000),
        Trade(3, d(1), Side.SELL, 100, 12_000_000),
    ]
    holding = Holding(trades_made, [], {d(0): 10_000_000, d(1): 12_000_000})
    assert time_weighted_index([holding])[-1][1] == pytest.approx(1.20)


# A5: events are editable


class Fake:
    name = "fake"

    def __init__(self, closes, splits=()):
        self.closes, self.splits = closes, list(splits)

    def fetch(self, ticker, *, is_index, start, end):
        if is_index:
            return Quotes([(DAY, Fraction(100_000))], [])
        return Quotes(self.closes, self.splits)


def test_a5_cash_on_imported_event_after_selling(db, epoch):
    trade(db, qty=105)
    prices.refresh_quotes(db, Fake([(DAY, Fraction(10))], [Split(d(3), 21, 20)]))
    trade(db, Side.SELL, qty=110, day=d(4))
    before = cash.cash_position(db).balance
    prices.update_split(db, epoch, asset(db), d(3), (21, 20, 0, None), d(3), 21, 20, 250, d(4))
    assert cash.cash_position(db).balance == before + 250
    assert prices.list_splits(db)[0].source == "yahoo"  # only the cash changed


def test_a5_correct_ratio_and_date_without_deleting(db, epoch):
    trade(db)
    prices.add_split(db, epoch, asset(db), d(2), 2, 1)
    prices.update_split(db, epoch, asset(db), d(2), (2, 1, 0, None), d(3), 3, 1, 0)
    event = prices.list_splits(db)[0]
    assert (event.ex_date, event.numerator, event.source) == (d(3), 3, "manual")


def test_a5_edit_is_checked(db, epoch):
    trade(db)
    prices.add_split(db, epoch, asset(db), d(2), 2, 1)
    trade(db, Side.SELL, qty=200, day=d(5))
    with pytest.raises(ConflictError):
        prices.update_split(db, epoch, asset(db), d(2), (9, 1, 0, None), d(2), 3, 1, 0)
    with pytest.raises(ValidationError):
        prices.update_split(db, epoch, asset(db), d(2), (2, 1, 0, None), d(2), 3, 2, 0)
    assert prices.list_splits(db)[0].numerator == 2


# A6: data outside the repository

REPO = Path(config.__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("platform", "xdg", "expected"),
    [
        ("darwin", None, "Library/Application Support/MyBudget"),
        ("linux", None, ".local/share/mybudget"),
        ("linux", "xdg", "xdg/mybudget"),
    ],
)
def test_a6_default_is_outside_the_repository(monkeypatch, tmp_path, platform, xdg, expected):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    if xdg:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / xdg))
    monkeypatch.setattr(config.sys, "platform", platform)
    found = config.default_data_dir()
    assert found == tmp_path / expected
    assert REPO not in found.parents


# A7: never a silent empty book


def test_a7_database_without_tables_is_refused(tmp_path):
    path = tmp_path / "finn_book.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    with pytest.raises(DomainError):
        Database.open(path)


def test_a7_missing_database_with_backups_is_refused(tmp_path):
    original = Database.open(tmp_path / "source" / "finn_book.db")
    data = tmp_path / "data"
    (data / "backups").mkdir(parents=True)
    shutil.copy(original.path, data / "backups" / "finn_book-backup-20260101-000000-000000.db")
    with pytest.raises(DomainError, match=" restore "):
        Database.open(data / "finn_book.db")
    assert not (data / "finn_book.db").exists()


def test_a7_missing_database_after_first_use_is_refused(db):
    db.path.unlink()
    with pytest.raises(DomainError, match=" new --yes"):
        Database.open(db.path)


def test_a7_cli_offers_restore_and_new(db, capsys):
    saved = backup.create_backup(db, db.path.parent / "backups")
    db.path.unlink()
    where = ["--data-dir", str(db.path.parent)]
    with pytest.raises(SystemExit):
        cli.main([*where, "demo"])
    assert saved.name in capsys.readouterr().err
    cli.main([*where, "restore", str(saved), "--yes"])
    assert db.path.exists()
    db.path.unlink()
    cli.main([*where, "new", "--yes"])
    assert entries.list_entries(Database.open(db.path)) == []


def test_a7_new_never_replaces_an_existing_database(db):
    entry(db, INCOME, 100)
    with pytest.raises(SystemExit):
        cli.main(["--data-dir", str(db.path.parent), "new", "--yes"])
    assert len(entries.list_entries(db)) == 1


def test_a7_restore_never_sets_aside_a_database_from_a_newer_version(db):
    good = db.path.parent / "good.db"
    good.write_bytes(backup.backup_bytes(db))
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '9999'")
        conn.commit()
    before = db.path.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(["--data-dir", str(db.path.parent), "restore", str(good), "--yes"])
    assert db.path.read_bytes() == before


# A8: automatic backup


def test_a8_one_backup_a_day(db, tmp_path):
    target = tmp_path / "b"
    made = autobackup.run_daily(db, target, DAY)
    assert made and made.exists()
    assert autobackup.run_daily(db, target, DAY) is None
    assert autobackup.run_daily(db, target, d(1))
    assert autobackup.latest(target) == d(1)


def test_a8_rotation_keeps_recent_days_and_a_year_of_months(db, tmp_path):
    target = tmp_path / "b"
    target.mkdir()
    end = date(2026, 12, 15)
    for back in range(1, 500):
        (target / f"finn_book-auto-{end - timedelta(days=back):%Y%m%d}.db").write_bytes(b"x")
    others = ["finn_book-antes-de-restaurar-20200101-000000-000000.db", "my-copy.db", "finn_book-auto-notes.db"]
    for name in others:
        (target / name).write_bytes(b"keep")

    autobackup.run_daily(db, target, end)

    kept = {p.name for p in target.iterdir()}
    assert set(others) <= kept
    automatic = sorted(autobackup.dated(target))
    assert all(end - timedelta(days=back) in automatic for back in range(autobackup.KEEP_DAYS))
    assert len({(day.year, day.month) for day in automatic}) == autobackup.KEEP_MONTHS
    assert len(automatic) <= autobackup.KEEP_DAYS + autobackup.KEEP_MONTHS


def test_a8_failed_backup_deletes_nothing(db, tmp_path, monkeypatch):
    target = tmp_path / "b"
    target.mkdir()
    old = target / "finn_book-auto-20200101.db"
    old.write_bytes(b"x")

    def full_disk(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(engine, "copy_database", full_disk)
    with pytest.raises(OSError, match="disk full"):
        autobackup.run_daily(db, target, DAY)
    assert os.listdir(target) == [old.name]


def test_a8_background_thread_backs_up_at_start(db, tmp_path):
    target = tmp_path / "b"
    with autobackup.AutoBackup(db, target).running() as ready:
        assert ready.wait(15)
    assert autobackup.latest(target) == dates.today()
