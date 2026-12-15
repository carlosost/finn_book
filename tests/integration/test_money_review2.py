"""Regressions from the second money-safety pass (N1..N9, and the parts of M04, M08, M09 left open)."""

import random
import sqlite3
import uuid
from contextlib import closing
from datetime import date
from itertools import permutations

import pytest

from finn_book import __main__ as cli
from finn_book import config
from finn_book.db import engine, lock, migrate
from finn_book.db.engine import Database
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.domain.performance import Holding, netted_purchases, time_weighted_index
from finn_book.domain.positions import Side, Trade
from finn_book.services import assets, backup, cash, categories, entries, prices, trades

DAY = date(2026, 3, 10)


def income(db, cents):
    category = categories.list_categories(db, categories.Kind.INCOME)[0].id
    data = entries.EntryInput(category, DAY, cents, True, False)
    entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


@pytest.fixture
def old_book(tmp_path, monkeypatch):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    old, new = tmp_path / "old", config.default_data_dir()
    income(Database.open(old / "finn_book.db"), 1_000)
    monkeypatch.setattr(cli, "previous_data_dir", lambda: old)
    return old, new


def test_n1_restore_includes_what_is_committed_in_a_wal(db, tmp_path):
    source = Database.open(tmp_path / "source" / "finn_book.db")
    with closing(sqlite3.connect(source.path, isolation_level=None)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("PRAGMA wal_autocheckpoint = 0")
        writer.execute(
            "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
            "VALUES (1, '2026-03-10', 70000, 1, 0, '', 'wal', 1)"
        )
        content = backup.read_backup(source.path, db.path.parent)
    backup.restore(db, content, tmp_path / "b")
    assert cash.cash_position(db).balance == 70_000


def test_n2_failed_import_keeps_the_guard(old_book):
    old, new = old_book
    (old / "finn_book.db").write_bytes(b"garbage" * 1000)
    with pytest.raises(SystemExit):
        cli.main(["restore", str(old / "finn_book.db"), "--yes"])
    assert not (new / "finn_book.db").exists()
    with pytest.raises(SystemExit):
        cli.main(["demo"])


def test_n2_warning_does_not_advise_deleting_unimported_data(old_book, caplog):
    old, new = old_book
    Database.open(new / "finn_book.db")
    cli.main(["demo"])
    assert str(old) in caplog.text and "remova" not in caplog.text


def brute_force(bought, sold):
    events = [("b", i) for i in range(len(bought))] + [("s", i) for i in range(len(bought))]
    best = None
    for order in permutations(events):
        seen, spent, peak = set(), 0, 0
        for kind, i in order:
            if kind == "b":
                seen.add(i)
                spent += bought[i]
                peak = max(peak, spent)
            elif i in seen:
                spent -= sold[i]
            else:
                break
        else:
            best = peak if best is None else min(best, peak)
    return sum(bought) - best


def test_n3_netting_matches_every_possible_order():
    rng = random.Random(13)  # noqa: S311
    for _ in range(1500):
        size = rng.randint(1, 4)
        bought = [rng.choice([0, rng.randint(0, 100)]) for _ in range(size)]
        sold = [rng.choice([0, rng.randint(0, 100)]) for _ in range(size)]
        assert netted_purchases(bought, sold) == brute_force(bought, sold), (bought, sold)


def test_n3_two_tickers_cannot_fund_each_other_in_a_circle():
    def holding(first):
        rows = [
            Trade(first, DAY, Side.BUY, 100, 10_000_000),
            Trade(first + 1, date(2026, 3, 11), Side.BUY, 100, 11_000_000),
            Trade(first + 2, date(2026, 3, 11), Side.SELL, 100, 12_000_000),
        ]
        return Holding(rows, [], {DAY: 10_000_000, date(2026, 3, 11): 12_000_000})

    assert time_weighted_index([holding(1), holding(10)])[-1][1] == pytest.approx(1.2333, abs=0.0001)


def test_n4_import_refuses_while_the_old_server_runs(old_book):
    old, new = old_book
    with lock.data_dir_lock(old), pytest.raises(SystemExit):
        cli.main(["restore", str(old / "finn_book.db"), "--yes"])
    assert not (new / "finn_book.db").exists()


def test_n5_off_cash_fraction_can_be_corrected_and_cleared(db, epoch):
    data = trades.TradeInput("PETR4", DAY, Side.BUY, 105, 10_000_000, False)
    trades.create_trade(db, epoch, str(uuid.uuid4()), data)
    asset = next(a.id for a in assets.list_assets(db) if a.ticker == "PETR4")
    ex, paid = date(2026, 3, 11), date(2026, 3, 12)
    prices.add_split(db, epoch, asset, ex, 1, 10, 5_000, paid)
    prices.update_split(db, epoch, asset, ex, (1, 10, 5_000, paid), ex, 1, 10, 5_000, None)
    assert cash.cash_position(db).balance == 0
    prices.update_split(db, epoch, asset, ex, (1, 10, 5_000, None), ex, 1, 10, 5_010, None)
    assert cash.cash_position(db).balance == 0
    assert prices.list_splits(db)[0].cash_in_lieu_cents == 5_010


def test_n6_damaged_restore_file_prints_no_commands_for_its_folder(db, tmp_path):
    damaged = tmp_path / "somewhere" / "file.db"
    damaged.parent.mkdir()
    damaged.write_bytes(b"garbage" * 1000)
    with pytest.raises(ValidationError) as caught:
        backup.read_backup(damaged, db.path.parent)
    assert "--data-dir" not in str(caught.value)


def test_n7_newer_version_is_recognised_before_integrity_checks(db):
    with closing(sqlite3.connect(db.path)) as conn:
        conn.create_function("from_the_future", 1, lambda value: 1, deterministic=True)
        conn.execute("CREATE TABLE future (x INTEGER CHECK (from_the_future(x)))")
        conn.execute("INSERT INTO future VALUES (1)")
        conn.execute("UPDATE alembic_version SET version_num = '9999'")
        conn.commit()
    with pytest.raises(migrate.SchemaError) as caught:
        migrate.check_is_ours(db.path)
    assert not isinstance(caught.value, migrate.UnreadableError)


def test_n9_old_backups_without_a_database_are_mentioned(old_book, capsys):
    old, new = old_book
    saved = backup.create_backup(Database(old / "finn_book.db"), old / "backups")
    (old / "finn_book.db").unlink()
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    assert saved.name in capsys.readouterr().err
    assert not (new / "finn_book.db").exists()


def test_m04_no_message_points_at_the_default_book():
    from finn_book import services, web

    for package in (services, web):
        root = __import__("pathlib").Path(package.__file__).parent
        for path in root.rglob("*.py"):
            assert "make restore" not in path.read_text(), path


def test_m08_failed_migration_still_allows_restore_and_new(db, monkeypatch):
    good = backup.create_backup(db, db.path.parent / "backups")

    def broken(path, *_args, **_kwargs):
        if path == db.path:
            raise migrate.MigrationError("orphan")
        return original(path, *_args, **_kwargs)

    original = migrate.upgrade
    real_needs = migrate.needs_upgrade
    monkeypatch.setattr(migrate, "upgrade", broken)
    monkeypatch.setattr(migrate, "needs_upgrade", lambda path, *a, **k: path == db.path or real_needs(path, *a, **k))
    cli.main(["--data-dir", str(db.path.parent), "restore", str(good), "--yes"])
    assert list((db.path.parent / "backups").glob("*ilegivel*"))
    cli.main(["--data-dir", str(db.path.parent), "new", "--yes"])


def test_m09_failed_copy_leaves_no_backup_file(db, tmp_path, monkeypatch):
    def fail(_source, target):
        target.touch()
        raise ConflictError("disk")

    monkeypatch.setattr(engine, "copy_database", fail)
    with pytest.raises(DomainError):
        engine.snapshot(db.path, tmp_path / "finn_book-antes-da-migracao.db")
    assert not list(tmp_path.glob("*.db"))


@pytest.mark.parametrize("action", ["restore", "new"])
def test_p1_leftover_wal_never_resurrects_old_data(db, action):
    good = backup.create_backup(db, db.path.parent / "backups")
    writer = sqlite3.connect(db.path, isolation_level=None)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.execute(
        "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
        "VALUES (1, '2026-03-10', 70000, 1, 0, '', 'wal', 1)"
    )
    wal = db.path.with_name("finn_book.db-wal")
    left_over = wal.read_bytes()
    writer.close()
    db.path.unlink()
    wal.write_bytes(left_over)
    assert engine.was_used(db.path)
    args = ["restore", str(good), "--yes"] if action == "restore" else ["new", "--yes"]
    cli.main(["--data-dir", str(db.path.parent), *args])
    assert cash.cash_position(Database.open(db.path)).balance == 0
    assert not wal.exists() or wal.read_bytes() != left_over


def test_p2_undecodable_version_is_unreadable(db):
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = CAST(X'FF30' AS TEXT)")
        conn.commit()
    with pytest.raises(migrate.UnreadableError):
        migrate.check_is_ours(db.path)


def test_p3_restore_from_a_read_only_copy_of_a_data_folder(db, tmp_path):
    source = Database.open(tmp_path / "copy" / "finn_book.db")
    lock_file = source.path.parent / ".lock"
    lock_file.touch()
    lock_file.chmod(0o400)
    cli.main(["--data-dir", str(db.path.parent), "restore", str(source.path), "--yes"])


def test_p3_same_folder_spelled_differently_is_not_another_book(db, tmp_path):
    (db.path.parent / ".lock").touch()
    alias = tmp_path / "alias"
    alias.symlink_to(db.path.parent)
    saved = engine.backup_name("backup")
    engine.snapshot(db.path, db.path.parent / saved)
    assert not cli.is_other_book(alias / saved, db.path.parent)
