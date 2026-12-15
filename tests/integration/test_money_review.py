"""Regressions from the money-safety review of part A (M01..M15)."""

import os
import shutil
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from finn_book import __main__ as cli
from finn_book import config
from finn_book.db import connection, migrate
from finn_book.db.engine import Database
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.domain.performance import Holding, time_weighted_index
from finn_book.domain.positions import Side, Trade
from finn_book.services import assets, backup, cash, categories, entries, portfolio, prices, trades

DAY = date(2026, 3, 10)


def d(n):
    return DAY + timedelta(days=n)


def income(db, cents):
    category = categories.list_categories(db, categories.Kind.INCOME)[0].id
    data = entries.EntryInput(category, DAY, cents, True, False)
    entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


def buy(db, qty=100, price=10_000_000, from_cash=True):
    data = trades.TradeInput("PETR4", DAY, Side.BUY, qty, price, from_cash)
    trades.create_trade(db, db.state().epoch, str(uuid.uuid4()), data)
    return next(a.id for a in assets.list_assets(db) if a.ticker == "PETR4")


def run(db, *args):
    cli.main(["--data-dir", str(db.path.parent), *map(str, args)])


def saved_backup(db):
    return backup.create_backup(db, db.path.parent / "backups")


def test_m01_locked_database_is_never_set_aside(db, capsys):
    good = saved_backup(db)
    income(db, 777_700)
    with closing(sqlite3.connect(db.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(SystemExit):
            run(db, "restore", good, "--yes")
        other.execute("ROLLBACK")
    assert cash.cash_position(db).balance == 777_700
    assert not list((db.path.parent / "backups").glob("*ilegivel*"))
    assert "danificado" not in capsys.readouterr().err


def test_m01_busy_is_a_conflict_not_damage(db):
    with closing(sqlite3.connect(db.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(ConflictError):
            migrate.check_is_ours(db.path)
        other.execute("ROLLBACK")


CRASH = """
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute("PRAGMA cache_size = 1")
c.execute("BEGIN")
c.execute("UPDATE entry SET amount_cents = 999")
os._exit(0)
"""


def test_m02_set_aside_keeps_the_hot_journal_with_its_database(db, tmp_path):
    good = saved_backup(db)
    with closing(sqlite3.connect(db.path)) as conn:
        conn.executemany(
            "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
            "VALUES (4, '2026-03-10', 100, 1, 0, ?, ?, 1)",
            [("x" * 200, str(i)) for i in range(2000)],
        )
        conn.commit()
    subprocess.run([sys.executable, "-I", "-c", CRASH, str(db.path)], check=True)
    assert db.path.with_name("finn_book.db-journal").exists()

    aside = backup.recover(db.path, good.read_bytes(), tmp_path / "b")

    with closing(sqlite3.connect(aside)) as conn:
        assert conn.execute("SELECT count(*) FROM entry WHERE amount_cents = 100").fetchone()[0] == 2000


@pytest.fixture
def old_book(tmp_path, monkeypatch):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    old, new = tmp_path / "old", config.default_data_dir()
    income(Database.open(old / "finn_book.db"), 100_000)
    monkeypatch.setattr(cli, "previous_data_dir", lambda: old)
    return old, new


def test_m03_old_location_is_never_adopted_silently(old_book, capsys):
    old, new = old_book
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    assert not (new / "finn_book.db").exists()
    assert str(old / "finn_book.db") in capsys.readouterr().err


def test_m03_old_location_is_brought_over_explicitly_and_kept(old_book):
    old, new = old_book
    cli.main(["restore", str(old / "finn_book.db"), "--yes"])
    assert cash.cash_position(Database.open(new / "finn_book.db")).balance == 100_000
    assert cash.cash_position(Database.open(old / "finn_book.db")).balance == 100_000


def test_m07_lost_new_book_is_not_replaced_by_the_old_copy(old_book, capsys):
    old, new = old_book
    current = Database.open(new / "finn_book.db")
    newest = saved_backup(current)
    current.path.unlink()
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    assert newest.name in capsys.readouterr().err
    assert not current.path.exists()


def test_m07_unused_old_book_is_mentioned(old_book, caplog):
    old, new = old_book
    Database.open(new / "finn_book.db")
    cli.main(["demo"])
    assert str(old) in caplog.text


def test_m04_printed_remedy_targets_the_same_directory(db):
    saved = saved_backup(db)
    db.path.unlink()
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    line = next(text for text in str(caught.value).splitlines() if saved.name in text)
    assert str(db.path.parent) in line.split("restore")[0]
    assert "--data-dir" in line


def test_m04_docker_remedy_is_a_docker_command(db, monkeypatch):
    monkeypatch.setenv("FINN_COMMAND", "docker compose run --rm app finn-book")
    db.path.unlink()
    with pytest.raises(DomainError, match="docker compose run --rm app finn-book"):
        Database.open(db.path)


def database_at_0001(tmp_path):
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
        for sql in (
            "INSERT INTO asset (ticker, kind) VALUES ('PETR4', 'stock')",
            "INSERT INTO trade (asset_id, date, side, quantity, price_e6, request_id, version) "
            "VALUES (2, '2026-03-10', 'buy', 105, 10000000, 't', 1)",
            "INSERT INTO split VALUES (2, '2026-03-11', 1, 10, 5000, 'manual')",
            "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
            "VALUES (1, '2026-03-12', 5000, 1, 0, '', 'e', 1)",
        ):
            conn.execute(sql)
        conn.commit()
    return path


def test_m06_migration_keeps_balance_with_fraction_cash(tmp_path):
    assert cash.cash_position(Database.open(database_at_0001(tmp_path))).balance == 5_000


def test_m13_fraction_cash_counts_on_the_day_it_was_paid(db, epoch):
    asset = buy(db, 105, from_cash=False)
    prices.add_split(db, epoch, asset, d(1), 1, 10, 5_000, d(20))
    cash.set_opening(db, epoch, d(5), 100_000, seen=None)
    assert cash.cash_position(db).balance == 105_000


def test_m13_payment_date_is_required_and_checked(db, epoch):
    asset = buy(db, 105)
    for paid in (None, DAY):
        with pytest.raises(ValidationError):
            prices.add_split(db, epoch, asset, d(1), 1, 10, 5_000, paid)


@pytest.mark.parametrize("content", [b"", b"garbage" * 1000, "no-tables", "foreign"])
def test_m08_new_and_restore_both_work_over_an_unreadable_file(db, content):
    good = saved_backup(db)

    def damage():
        db.path.unlink()
        if isinstance(content, bytes):
            db.path.write_bytes(content)
            return
        with closing(sqlite3.connect(db.path)) as conn:
            conn.execute("CREATE TABLE other (x)" if content == "foreign" else "PRAGMA user_version = 1")
            conn.commit()

    damage()
    run(db, "new", "--yes")
    assert entries.list_entries(Database.open(db.path)) == []
    assert list((db.path.parent / "backups").glob("*ilegivel*"))
    damage()
    run(db, "restore", good, "--yes")
    Database.open(db.path)


def test_m08_damaged_old_location_does_not_block_restore_or_new(old_book, tmp_path):
    old, new = old_book
    (old / "finn_book.db").write_bytes(b"")
    cli.main(["new", "--yes"])
    assert (new / "finn_book.db").exists()


def test_m08_running_app_never_creates_an_empty_file(db):
    db.path.unlink()
    with pytest.raises(Exception):  # noqa: B017
        db.state()
    assert not db.path.exists()
    with pytest.raises(DomainError):
        saved_backup(db)
    assert not db.path.exists()


def test_m09_suggests_a_real_backup(db):
    wanted = saved_backup(db)
    for number, label in enumerate(("antes-de-restaurar", "ilegivel"), start=1):
        other = wanted.with_name(f"finn_book-{label}-20990101-000000-000000.db")
        shutil.copy(wanted, other)
        os.utime(other, (wanted.stat().st_mtime + number * 100,) * 2)
    db.path.unlink()
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    assert wanted.name in str(caught.value) and "ilegivel" not in str(caught.value)


def test_m10_one_share_does_not_distort_the_return():
    a = [Trade(1, d(0), Side.BUY, 100, 10_000_000), Trade(2, d(1), Side.SELL, 100, 10_000_000)]
    b = Holding([Trade(3, d(1), Side.BUY, 100, 10_000_000)], [], {d(1): 11_000_000})
    plain = time_weighted_index([Holding(a, [], {}), b])[-1][1]
    tiny = [*a, Trade(4, d(1), Side.BUY, 1, 10_000_000)]
    assert plain == pytest.approx(1.10)
    assert time_weighted_index([Holding(tiny, [], {}), b])[-1][1] == pytest.approx(1.099, abs=0.002)


def test_m11_entry_order_does_not_change_the_mark():
    def holding(buy_id, sell_id):
        rows = [Trade(buy_id, d(1), Side.BUY, 100, 11_000_000), Trade(sell_id, d(1), Side.SELL, 100, 12_000_000)]
        return Holding([Trade(1, d(0), Side.BUY, 100, 10_000_000), *rows], [], {})

    assert holding(2, 3).mark(d(1)) == holding(3, 2).mark(d(1)) == 12_000_000


def test_m12_ratio_edit_cannot_create_a_duplicate(db, epoch):
    asset = buy(db)
    prices.add_split(db, epoch, asset, d(1), 2, 1)
    prices.add_split(db, epoch, asset, d(5), 3, 1)
    with pytest.raises(ValidationError):
        prices.update_split(db, epoch, asset, d(5), (3, 1, 0, None), d(5), 2, 1, 0)


def test_m14_refusal_explains_how_to_undo(db, epoch):
    income(db, 100)
    cash.set_opening(db, epoch, d(2), 0, seen=None)
    entries.set_settled(db, entries.list_entries(db)[0].ref, False)
    row = entries.list_entries(db)[0]
    with pytest.raises(ValidationError, match="mantenha a data"):
        entries.set_settled(db, row.ref, True)
    entries.update_entry(db, row.ref, entries.EntryInput(row.category_id, row.date, 100, True, False))


def test_m15_sub_cent_purchase_keeps_net_worth_to_the_cent(db):
    income(db, 200_000)
    buy(db, 100, 9_900_050)
    buy(db, 1, 10_000_100)
    position = cash.cash_position(db)
    spent = sum(round(item.value) for item in trades.list_trades(db))
    assert position.balance == 200_000 - spent


def test_m15_single_sub_cent_purchase_is_neutral(db):
    income(db, 200_000)
    buy(db, 100, 9_900_050)
    assert cash.cash_position(db).balance + round(portfolio.market_value(db)) == 200_000


def test_m15_help_names_no_stale_location():
    assert "./data" not in cli._parser().format_help()
    assert Path(cli.__file__).exists()
