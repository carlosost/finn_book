"""Regressions from the independent review of the 1.0.1 backup fix (W1..W9)."""

import os
import signal
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from webkit import Client

from finn_book import __main__ as cli
from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.domain.errors import DomainError
from finn_book.services import autobackup, backup, categories, entries
from finn_book.web.app import create_app


def add(db, count=1):
    category = categories.list_categories(db, categories.Kind.INCOME)[0].id
    for _ in range(count):
        data = entries.EntryInput(category, date(2026, 3, 10), 100, True, False)
        entries.create_entry(db, db.state().epoch, str(uuid.uuid4()), data)


def rows(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT count(*) FROM entry").fetchone()[0]


@pytest.fixture
def folder(db):
    return db.path.parent / "backups"


def lose(db):
    db.path.unlink()
    with pytest.raises(DomainError) as caught:
        Database.open(db.path)
    return str(caught.value)


def suggested(message):
    line = next(text for text in message.splitlines() if "Para restaurar o backup sugerido" in text)
    return Path(line.split(" restore ", 1)[1].rsplit(" --yes", 1)[0].strip("'"))


def test_w1_handler_never_raises():
    cli._stop(signal.SIGTERM, None)
    cli._stop(signal.SIGINT, None)
    assert cli.stop_requested()
    cli._reset_stop()


def test_w2_clock_set_back_neither_deletes_nor_hides_new_backups(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    for _ in range(autobackup.KEEP_RECENT):
        add(db)
        auto.tick()
    ahead = time.time() + 86_400
    for item in folder.glob("*.db"):
        os.utime(item, (ahead, ahead))
    for _ in range(10):
        add(db)
        auto.tick()
    total = autobackup.KEEP_RECENT + 10
    assert total in {rows(item) for item in autobackup.recent(folder)}
    assert rows(suggested(lose(db))) == total


def test_w2_copied_folder_without_times_keeps_the_order(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    for _ in range(6):
        add(db)
        auto.tick()
    when = time.time()
    for item in folder.glob("*.db"):
        os.utime(item, (when - rows(item), when - rows(item)))  # oldest content looks newest
    assert rows(suggested(lose(db))) == 6


def test_w2_a_new_daily_older_than_the_kept_ones_survives(db, folder):
    folder.mkdir(exist_ok=True)
    for day in range(1, 29):
        for month in (11, 12):
            (folder / f"finn_book-auto-2027{month}{day:02d}.db").write_bytes(b"x")
    for month in range(1, 11):
        (folder / f"finn_book-auto-2027{month:02d}01.db").write_bytes(b"x")
    made = autobackup.run_daily(db, folder, date(2026, 12, 15))
    assert made.exists()


def test_w3_a_replaced_books_last_copy_is_never_rotated_away(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db, 50)
    auto.tick()
    db.path.unlink()
    fresh = Database.create(db.path)
    auto = autobackup.AutoBackup(fresh, folder)
    auto.tick()
    for _ in range(autobackup.KEEP_RECENT + 3):
        add(fresh)
        auto.tick()
    assert 50 in {rows(item) for item in folder.glob("*.db")}


def test_w3_mass_deletion_keeps_the_days_fullest_copy(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db, 40)
    auto.tick()
    for item in entries.list_entries(db)[:38]:
        entries.delete_entry(db, item.ref)
        auto.tick()
    assert 40 in {rows(item) for item in folder.glob("*.db")}


def test_w3_bad_copies_neither_pile_up_nor_evict_good_ones(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    for _ in range(5):
        add(db)
        auto.tick()
    good = set(autobackup.recent(folder))
    real = autobackup.read_contents
    monkeypatch.setattr(autobackup, "read_contents", lambda path: None)
    for _ in range(autobackup.KEEP_RECENT + 5):
        add(db)
        assert auto.tick() is False
    assert set(autobackup.recent(folder)) == good
    monkeypatch.setattr(autobackup, "read_contents", real)
    auto.tick()
    assert good <= set(autobackup.recent(folder))


def test_w4_failed_last_backup_is_reported(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    with auto.running() as ready:
        assert ready.wait(15)
        add(db)

        def full_disk(*_args, **_kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(backup, "create_backup", full_disk)
    assert auto.saved_on_stop is False


def test_w5_settings_still_open_when_the_backup_folder_is_unreadable(db, folder):
    folder.mkdir(exist_ok=True)
    folder.chmod(0)
    try:
        client = Client(create_app(Settings(data_dir=db.path.parent), db))
        response = client.fire("url.pathname", "page.children", {"url.pathname": "/configuracoes"})
        assert "backup-download" in response.get_data(as_text=True)
    finally:
        folder.chmod(0o700)


def test_w5_shell_renders_with_the_warning_when_the_database_is_gone(db, folder):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    client = Client(create_app(Settings(data_dir=db.path.parent), db, backups=auto))
    db.path.unlink()
    assert client.get("/_dash-layout").status_code == 200
    response = client.fire("poll.n_intervals", "backup-alert.children", {"poll.n_intervals": 1})
    assert client.updates(response)["backup-alert.children"]


def test_w6_optimizer_statistics_do_not_make_backups_unrestorable(db, folder, tmp_path):
    add(db)
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("ANALYZE")
        conn.commit()
    saved = backup.create_backup(db, folder)
    backup.restore(db, saved.read_bytes(), tmp_path / "b")


def test_w6_what_restore_would_refuse_is_never_suggested(db, folder):
    add(db)
    good = backup.create_backup(db, folder)
    add(db)
    bad = backup.create_backup(db, folder)
    with closing(sqlite3.connect(bad)) as conn:
        conn.execute("CREATE TABLE extra (x)")
        conn.commit()
    assert suggested(lose(db)).name == good.name


def test_w6_unrestorable_live_data_is_reported(db, folder):
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("CREATE TABLE extra (x)")
        conn.commit()
    auto = autobackup.AutoBackup(db, folder)
    assert auto.tick() is False
    assert auto.problem()


def test_w7_same_revision_different_data_is_backed_up(db, folder):
    add(db)
    autobackup.AutoBackup(db, folder).tick()
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("UPDATE entry SET amount_cents = 999")  # revision untouched
        conn.commit()
    autobackup.AutoBackup(db, folder).tick()
    found = set()
    for item in folder.glob("*.db"):
        with closing(sqlite3.connect(item)) as conn:
            found |= {row[0] for row in conn.execute("SELECT amount_cents FROM entry")}
    assert 999 in found


def test_w8_fuller_backup_is_flagged_however_old(db, folder):
    add(db, 50)
    full = backup.create_backup(db, folder)
    db.path.unlink()
    fresh = Database.create(db.path)
    for _ in range(8):
        add(fresh)
        backup.create_backup(fresh, folder)
    message = lose(fresh)
    assert "mais registros" in message and full.name in message


def test_w8_empty_previous_book_is_not_offered_over_its_backup(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    old = tmp_path / "old"
    book = Database.open(old / "finn_book.db")
    add(book, 3)
    full = backup.create_backup(book, old / "backups")
    for item in entries.list_entries(book):
        entries.delete_entry(book, item.ref)
    monkeypatch.setattr(cli, "previous_data_dir", lambda: old)
    with pytest.raises(SystemExit):
        cli.main(["demo"])
    bring = next(line for line in capsys.readouterr().err.splitlines() if "Para trazê-los" in line)
    assert full.name in bring


def test_w8_newer_version_backup_is_labelled(db, folder):
    add(db)
    backup.create_backup(db, folder)
    newer = backup.create_backup(db, folder)
    with closing(sqlite3.connect(newer)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '9999'")
        conn.commit()
    assert "versão mais nova" in lose(db)


def test_w9_hung_backup_does_not_hide_the_warning(db, folder, monkeypatch):
    auto = autobackup.AutoBackup(db, folder)
    auto.tick()
    add(db)
    monkeypatch.setattr(autobackup, "STALE_AFTER_SECONDS", -1)
    with db.exclusive():
        began = time.monotonic()
        import threading

        found = []
        worker = threading.Thread(target=lambda: found.append(auto.problem()), daemon=True)
        worker.start()
        worker.join(3)
        assert found and found[0] and time.monotonic() - began < 3
