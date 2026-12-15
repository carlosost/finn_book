"""1.0.1: a backup is only good if the work is in it (V1..V3; V4 is the acceptance test in e2e)."""

import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import date, timedelta

import pytest
from webkit import Client

from finn_book import __main__ as cli
from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.domain.errors import DomainError
from finn_book.domain.positions import Side
from finn_book.services import autobackup, backup, cash, categories, entries, trades
from finn_book.web.app import create_app

DAY = date(2026, 3, 10)


def add(db, cents=100, day=DAY):
    category = categories.list_categories(db, categories.Kind.INCOME)[0].id
    data = entries.EntryInput(category, day, cents, True, False)
    entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


def rows(path, table="entry"):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def newest(folder):
    return max(folder.glob("*.db"), key=lambda item: item.stat().st_mtime_ns)


@pytest.fixture
def folder(db):
    return db.path.parent / "backups"


# V1: back up after changes and when stopping


def test_v1_a_change_is_backed_up_after_the_daily_one_exists(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    assert auto.tick()
    add(db)
    assert auto.tick()
    assert rows(newest(folder)) == 1


def test_v1_everything_that_is_money_is_in_the_backup(db, folder, epoch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    cash.set_opening(db, epoch, DAY, 1_234_567, seen=None)
    add(db, 850_000)
    data = trades.TradeInput("PETR4", DAY, Side.BUY, 37, 31_470_000)
    trades.create_trade(db, epoch, str(uuid.uuid4()), data)
    auto.tick()
    copy = folder.parent / "copy.db"
    shutil.copy(newest(folder), copy)
    assert cash.cash_position(Database(copy)).balance == 1_234_567 + 850_000 - 37 * 3147


def test_v1_no_change_means_no_new_file(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    before = sorted(folder.iterdir())
    auto.tick()
    autobackup.AutoBackup(db, folder).tick()  # nor after a restart
    assert sorted(folder.iterdir()) == before


def test_v1_start_covers_what_the_last_run_did_not(db, folder):
    autobackup.AutoBackup(db, folder).tick()
    add(db)  # as after a kill -9
    autobackup.AutoBackup(db, folder).tick()
    assert rows(newest(folder)) == 1


def test_v1_stopping_backs_up_the_last_change(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    with auto.running() as ready:
        assert ready.wait(15)
        add(db)
    assert rows(newest(folder)) == 1


def test_v1_interval_is_within_the_promised_minute():
    assert autobackup.CHECK_EVERY_SECONDS <= 30


def test_v1_deleted_backup_is_written_again(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db)
    auto.tick()
    newest(folder).unlink()
    auto.tick()
    assert rows(newest(folder)) == 1


def test_v1_recent_rotation_never_touches_daily_or_other_files(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    others = ["my-copy.db", "finn_book-antes-de-restaurar-20200101-000000-000000.db", "finn_book-recente-notes.db"]
    for name in others:
        (folder / name).write_bytes(b"keep")
    for cents in range(1, autobackup.KEEP_RECENT + 8):
        add(db, cents)
        assert auto.tick()
    names = {item.name for item in folder.iterdir()}
    assert set(others) <= names
    assert len(autobackup.recent(folder)) == autobackup.KEEP_RECENT
    assert autobackup.dated(folder)
    assert rows(max(autobackup.recent(folder), key=lambda item: item.stat().st_mtime_ns)) == autobackup.KEEP_RECENT + 7


def test_v1_cli_changes_are_backed_up_immediately(tmp_path):
    data = tmp_path / "book"
    cli.main(["--data-dir", str(data), "demo"])
    assert rows(newest(data / "backups")) == 131
    source = Database.open(tmp_path / "source" / "finn_book.db")
    add(source)
    cli.main(["--data-dir", str(data), "restore", str(source.path), "--yes"])
    assert rows(newest(data / "backups")) == 1


# V2: a failure is visible


def test_v2_failure_is_reported_and_clears_when_it_works(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db)
    real = backup.create_backup

    def full_disk(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(backup, "create_backup", full_disk)
    assert auto.tick() is False
    assert "disk full" in auto.problem()
    monkeypatch.setattr(backup, "create_backup", real)
    assert auto.tick()
    assert auto.problem() is None


def test_v2_out_of_date_is_reported(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    assert auto.problem() is None
    add(db)
    monkeypatch.setattr(autobackup, "STALE_AFTER_SECONDS", -1)
    assert "atrasado" in auto.problem()


def test_v2_missing_database_while_running_is_reported(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    db.path.unlink()
    assert auto.problem()
    assert not db.path.exists()


def test_v2_banner_shows_in_the_app(db, folder):
    class Failing:
        def problem(self):
            return "O backup automático falhou: disk full"

    client = Client(create_app(Settings(data_dir=db.path.parent), db, backups=Failing()))
    response = client.fire("poll.n_intervals", "backup-alert.children", {"poll.n_intervals": 1})
    assert "disk full" in str(client.updates(response))


# V3: what each backup contains


def lose(db):
    db.path.unlink()
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    return str(caught.value)


def remedy(message):
    return next(line for line in message.splitlines() if "Para restaurar" in line)


def test_v3_message_says_what_each_backup_holds(db, folder, epoch):
    empty = backup.create_backup(db, folder)
    cash.set_opening(db, epoch, DAY, 100, seen=None)
    for offset in range(3):
        add(db, day=DAY + timedelta(days=offset))
    full = backup.create_backup(db, folder)
    message = lose(db)
    assert full.name in remedy(message)
    listed = {
        name: next(x for x in message.splitlines() if x.startswith("  ") and name in x)
        for name in (empty.name, full.name)
    }
    assert "VAZIO" in listed[empty.name]
    for part in ("3 lançamentos", "0 operações", "saldo inicial", "12/03/2026"):
        assert part in listed[full.name]


def test_v3_an_empty_backup_is_not_offered_over_one_with_data(db, folder):
    add(db)
    full = backup.create_backup(db, folder)
    db.path.unlink()
    Database.create(db.path)
    backup.create_backup(Database(db.path), folder)
    assert full.name in remedy(lose(db))


def test_v3_a_smaller_newer_backup_is_flagged(db, folder):
    for _ in range(3):
        add(db)
    backup.create_backup(db, folder)
    db.path.unlink()
    small = Database.create(db.path)
    add(small)
    backup.create_backup(small, folder)
    assert "mais registros" in lose(db)


def test_v3_unreadable_backup_is_never_suggested(db, folder):
    add(db)
    good = backup.create_backup(db, folder)
    (folder / "finn_book-recente-20991231-000000-000000.db").write_bytes(b"garbage" * 1000)
    assert good.name in remedy(lose(db))


@pytest.mark.parametrize("content", [b"", b"garbage" * 1000])
def test_v3_damaged_database_lists_the_backups_too(db, folder, content):
    add(db)
    good = backup.create_backup(db, folder)
    db.path.write_bytes(content)
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    assert good.name in remedy(str(caught.value))


def test_v3_restore_says_what_came_back(db, folder, capsys):
    add(db)
    good = backup.create_backup(db, folder)
    db.path.unlink()
    cli.main(["--data-dir", str(db.path.parent), "restore", str(good), "--yes"])
    assert "1 lançamento," in capsys.readouterr().out
