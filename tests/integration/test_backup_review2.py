"""Regressions from the second review pass of the 1.0.1 backup fix (X1..X9)."""

import os
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import closing
from datetime import date

import pytest
from webkit import Client

from finn_book import __main__ as cli
from finn_book.config import Settings
from finn_book.db import engine
from finn_book.db.engine import Database
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.services import autobackup, backup, categories, entries
from finn_book.web.app import create_app


def add(db, count=1):
    category = categories.list_categories(db, categories.Kind.INCOME)[0].id
    for _ in range(count):
        data = entries.EntryInput(category, date(2026, 3, 10), 100, True, False)
        entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


def ids(path):
    with closing(sqlite3.connect(path)) as conn:
        return {row[0] for row in conn.execute("SELECT id FROM entry")}


@pytest.fixture
def folder(db):
    return db.path.parent / "backups"


def lose(db):
    db.path.unlink()
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    return str(caught.value)


def test_x1_dedupe_never_trusts_an_unverified_copy(db, folder):
    add(db, 2)
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    damaged = autobackup.newest(folder)
    content = bytearray(damaged.read_bytes())
    content[36:40] = (7).to_bytes(4, "big")  # freelist count: same dump, fails integrity_check
    damaged.write_bytes(content)
    auto.tick(certain=True)
    assert autobackup.newest(folder) != damaged


def test_x2_commit_in_a_wal_is_backed_up(db, folder):
    with closing(sqlite3.connect(db.path, isolation_level=None)) as reader:
        reader.execute("PRAGMA journal_mode = WAL")
        reader.execute("SELECT count(*) FROM entry").fetchone()
        auto = autobackup.AutoBackup(db, folder)
        auto.tick()
        add(db, 5)
        auto.tick()
        assert len(ids(autobackup.newest(folder))) == 5


def test_x2_commit_with_unchanged_stat_is_backed_up(db, folder, monkeypatch):
    monkeypatch.setattr(autobackup, "_file_key", lambda _path: (1, 1, 1))
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db)
    auto.tick()
    assert len(ids(autobackup.newest(folder))) == 1


def test_x3_delete_then_retype_keeps_the_originals(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db, 20)
    auto.tick()
    originals = {item.ref.id for item in entries.list_entries(db)}
    for item in entries.list_entries(db):
        entries.delete_entry(db, item.ref)
        auto.tick()
    for _ in range(21):
        add(db)
        auto.tick()
    assert any(originals <= ids(item) for item in folder.glob("*.db"))


def test_x4_unreadable_folder_is_said_at_recovery(db, folder):
    backup.create_backup(db, folder)
    folder.chmod(0)
    try:
        assert "Não consigo ler a pasta" in lose(db)
    finally:
        folder.chmod(0o700)


def test_x5_poll_does_not_wait_for_a_stuck_backup(db):
    client = Client(create_app(Settings(data_dir=db.path.parent), db))
    answered = []
    with db.exclusive():
        # In a thread, so a regression fails here instead of hanging the suite.
        poll = threading.Thread(
            target=lambda: answered.append(client.fire("poll.n_intervals", "changed.data", {"poll.n_intervals": 1})),
            daemon=True,
        )
        poll.start()
        poll.join(4)
        in_time = not poll.is_alive()
    poll.join(5)
    assert in_time
    assert answered[0].status_code == 204


@pytest.fixture
def old_book(tmp_path, monkeypatch):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    old = tmp_path / "old"
    monkeypatch.setattr(cli, "previous_data_dir", lambda: old)
    return Database.open(old / "finn_book.db")


def test_x6_fuller_backup_beside_the_old_book_is_flagged(old_book, capsys):
    add(old_book, 5)
    full = backup.create_backup(old_book, old_book.path.parent / "backups")
    for item in entries.list_entries(old_book)[1:]:
        entries.delete_entry(old_book, item.ref)
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    said = capsys.readouterr().err
    assert "ATENÇÃO" in said
    assert any("restore" in line and full.name in line for line in said.splitlines())
    assert "  > " not in said


def test_x6_unusable_old_backups_still_stop_a_silent_empty_book(old_book, capsys):
    saved = backup.create_backup(old_book, old_book.path.parent / "backups")
    saved.write_bytes(b"garbage" * 1000)
    old_book.path.unlink()
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    assert str(saved.parent) in capsys.readouterr().err


def test_x7_no_temp_folder_does_not_condemn_backups(db, folder, monkeypatch):
    add(db)
    good = backup.create_backup(db, folder)
    monkeypatch.setattr(tempfile, "tempdir", str(db.path.parent / "nowhere"))
    message = lose(db)
    assert "NÃO restaurável" not in message
    assert good.name in next(line for line in message.splitlines() if "Para restaurar" in line)


def test_x8_newer_unnumbered_file_is_flagged(db, folder):
    add(db)
    backup.create_backup(db, folder)
    entries.set_settled(db, entries.list_entries(db)[0].ref, False)  # same count, newer data
    downloaded = folder / "mybudget-backup.db"
    downloaded.write_bytes(backup.backup_bytes(db))
    later = time.time() + 600
    os.utime(downloaded, (later, later))
    message = lose(db)
    assert "ATENÇÃO" in message and downloaded.name in message


def test_x8_foreign_header_does_not_break_the_numbering(db, folder):
    folder.mkdir(exist_ok=True)
    with closing(sqlite3.connect(folder / "other.db")) as conn:
        conn.execute("CREATE TABLE x (y)")
        conn.execute("PRAGMA user_version = 2147483640")
        conn.commit()
    made = []
    for _ in range(10):
        add(db)
        made.append(backup.create_backup(db, folder))
    assert made[-1].name in next(line for line in lose(db).splitlines() if "Para restaurar" in line)


def test_x9_malformed_old_schema_is_a_validation_error(db, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(backup.backup_bytes(db))
    with closing(sqlite3.connect(bad)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '0001'")  # says 0001, already has 0002's schema
        conn.commit()
    with pytest.raises(ValidationError):
        backup.restore(db, bad.read_bytes(), tmp_path / "b")


def test_y1_failed_verification_neither_piles_up_nor_evicts(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    for _ in range(5):
        add(db)
        auto.tick()
    good = set(autobackup.recent(folder))

    def cannot_check(_path):
        raise ConflictError("no scratch space")

    real = autobackup.read_contents
    monkeypatch.setattr(autobackup, "read_contents", cannot_check)
    for _ in range(autobackup.KEEP_RECENT + 5):
        add(db)
        assert auto.tick() is False
    assert set(autobackup.recent(folder)) == good
    monkeypatch.setattr(autobackup, "read_contents", real)
    assert auto.tick()
    assert good <= set(autobackup.recent(folder))


def test_y1_verification_retries_next_to_the_file(db, folder, monkeypatch, tmp_path):
    add(db)
    saved = backup.create_backup(db, folder)
    broken = tmp_path / "broken-temp"
    broken.mkdir()
    real = engine.copy_database

    def copy(source, target):
        if broken in target.parents:
            raise ConflictError("cannot write there")
        return real(source, target)

    monkeypatch.setattr(tempfile, "tempdir", str(broken))
    monkeypatch.setattr(engine, "copy_database", copy)
    assert engine.read_contents(saved).entries == 1


def test_y2_renamed_file_number_is_not_trusted(db, folder):
    add(db)
    old = backup.create_backup(db, folder)
    renamed = old.with_name("meu-backup.db")
    old.rename(renamed)
    with closing(sqlite3.connect(renamed)) as conn:
        conn.execute("PRAGMA user_version = 900")
    add(db, 5)
    current = backup.create_backup(db, folder)
    assert current.name in next(line for line in lose(db).splitlines() if "Para restaurar" in line)


def test_y3_outside_copy_is_flagged_even_seconds_later(db, folder):
    add(db)
    saved = backup.create_backup(db, folder)
    entries.set_settled(db, entries.list_entries(db)[0].ref, False)
    outside = folder / "mybudget-backup.db"
    outside.write_bytes(backup.backup_bytes(db))
    later = saved.stat().st_mtime + 5
    os.utime(outside, (later, later))
    assert outside.name in next(line for line in lose(db).splitlines() if "ATENÇÃO" in line)


def test_y4_backup_to_another_folder_is_unnumbered(db, tmp_path):
    from finn_book.db.contents import numbered

    cli.main(["--data-dir", str(db.path.parent), "backup", "--to", str(tmp_path / "elsewhere")])
    made = next((tmp_path / "elsewhere").glob("*.db"))
    assert not numbered(made)
