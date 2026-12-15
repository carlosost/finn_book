import re
import shutil
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import date

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import select

from finn_book.db import connection, engine, lock, migrate
from finn_book.db.engine import Database
from finn_book.db.models import Base, Category, Entry
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.services import backup


def add_entry(db, cents=100, note="x"):
    with db.write(db.state().epoch) as session:
        category = session.scalars(select(Category)).first()
        session.add(
            Entry(
                category_id=category.id,
                date=date(2026, 1, 2),
                amount_cents=cents,
                settled=True,
                fixed=False,
                description=note,
                request_id=str(uuid.uuid4()),
            )
        )


def notes(db):
    with db.read() as session:
        return sorted(session.scalars(select(Entry.description)))


def raw(path, sql):
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute(sql).fetchall()
        conn.commit()
        return rows


def test_models_match_migrations(db):
    eng = connection.make_engine(db.path)
    with eng.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


def test_model_checks_match_migration(db, tmp_path):
    # compare_metadata does not look at CHECK constraints.
    other = tmp_path / "models.db"
    other.touch()
    eng = connection.make_engine(other)
    Base.metadata.create_all(eng)
    eng.dispose()

    def checks(path):
        found = set()
        for (sql,) in raw(path, "SELECT sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL"):
            for match in re.finditer(r"CONSTRAINT (\w+) CHECK \(", sql):
                depth, end = 1, match.end()
                while depth:
                    depth += {"(": 1, ")": -1}.get(sql[end], 0)
                    end += 1
                found.add((match[1], " ".join(sql[match.end() : end - 1].split())))
        assert len(found) >= 20
        return found

    assert checks(other) == checks(db.path)


def test_c6_fresh_start_has_defaults(db):
    with db.read() as session:
        assert len(session.scalars(select(Category)).all()) == 8
    assert raw(db.path, "PRAGMA application_id")[0][0] == migrate.APPLICATION_ID


def test_reopen_keeps_everything(db):
    add_entry(db, note="keep")
    assert notes(Database.open(db.path)) == ["keep"]
    assert not (db.path.parent / "backups").exists()


@pytest.mark.parametrize(
    "values",
    ["'2026-01-02', 1.5", "'2026-01-02', 0", "'2026-01-02', -5", "'2026-02-30', 100", "'2026-1-2', 100"],
)
def test_constraints_reject_bad_rows(db, values):
    with pytest.raises(sqlite3.IntegrityError):
        raw(
            db.path,
            f"INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, "  # noqa: S608
            f"version) VALUES (1, {values}, 1, 0, '', 'r', 1)",
        )


def test_foreign_keys_are_on(db, epoch):
    with pytest.raises(ConflictError), db.write(epoch) as session:
        session.add(
            Entry(
                category_id=999,
                date=date(2026, 1, 1),
                amount_cents=1,
                settled=True,
                fixed=False,
                description="",
                request_id="r",
            )
        )


def test_failed_write_rolls_back(db, epoch):
    before = db.state()
    with pytest.raises(RuntimeError), db.write(epoch) as session:
        session.add(Category(kind="income", name="X", name_key="x"))
        session.flush()
        raise RuntimeError
    assert db.state() == before
    with db.read() as session:
        assert len(session.scalars(select(Category)).all()) == 8


def test_c4_concurrent_writes_all_survive(db):
    threads = [threading.Thread(target=add_entry, args=(db, 100, f"n{i:02}")) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert notes(db) == [f"n{i:02}" for i in range(20)]
    assert db.state().revision == 20


REBUILD = """
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"


def upgrade():
    with op.batch_alter_table("category", recreate="always") as batch:
        batch.add_column(sa.Column("note", sa.String(5)))
{extra}
"""


def scripts_with(tmp_path, extra=""):
    target = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS, target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / "versions" / "v0003_test.py").write_text(REBUILD.format(extra=extra))
    return target


def test_parent_rebuild_keeps_children_and_backs_up_first(db, tmp_path):
    add_entry(db, note="child")
    upgraded = Database.open(db.path, scripts_with(tmp_path))
    assert notes(upgraded) == ["child"]
    assert "note" in raw(db.path, "SELECT sql FROM sqlite_master WHERE name = 'category'")[0][0]
    assert len(list((db.path.parent / "backups").iterdir())) == 1


def test_failed_migration_rolls_back_completely(db, tmp_path):
    add_entry(db, note="child")
    scripts = scripts_with(tmp_path, '    op.execute("DELETE FROM category")')
    with pytest.raises(migrate.SchemaError):
        Database.open(db.path, scripts)
    assert notes(Database.open(db.path)) == ["child"]


@pytest.mark.parametrize("content", [b"not a database at all" * 100, b"SQLite format 3\x00" + b"\xff" * 500])
def test_c8_unreadable_database_is_never_treated_as_empty(tmp_path, content):
    path = tmp_path / "finn_book.db"
    path.write_bytes(content)
    with pytest.raises(DomainError):
        Database.open(path)
    assert path.read_bytes() == content


def test_newer_and_foreign_databases_are_refused(db, tmp_path):
    raw(db.path, "UPDATE alembic_version SET version_num = '9999'")
    with pytest.raises(migrate.SchemaError):
        Database.open(db.path)
    foreign = tmp_path / "other.db"
    raw(foreign, "CREATE TABLE someone_else (x)")
    with pytest.raises(migrate.SchemaError):
        Database.open(foreign)


def test_backup_and_restore_round_trip(db, tmp_path):
    add_entry(db, note="original")
    content = backup.backup_bytes(db)
    add_entry(db, note="later")
    stale = db.state().epoch

    safety = backup.restore(db, content, tmp_path / "b")

    assert notes(db) == ["original"]
    assert notes(Database.open(safety)) == ["later", "original"]
    with pytest.raises(ConflictError), db.write(stale):
        pass


def test_create_backup(db, tmp_path):
    add_entry(db)
    made = backup.create_backup(db, tmp_path / "b")
    assert notes(Database.open(made)) == ["x"]


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TRIGGER evil AFTER INSERT ON entry BEGIN DELETE FROM entry; END",
        "CREATE VIEW sneaky AS SELECT 1",
        "CREATE TABLE extra (x)",
        "DROP INDEX ix_entry_date",
        "UPDATE alembic_version SET version_num = '9999'",
        "DELETE FROM meta",
        "INSERT INTO entry (category_id, date, amount_cents, settled, fixed, description, request_id, version) "
        "VALUES (999, '2026-01-01', 5, 1, 0, '', 'r', 1)",
    ],
)
def test_restore_rejects_tampered_backups(db, tmp_path, sql):
    add_entry(db, note="precious")
    bad = tmp_path / "bad.db"
    bad.write_bytes(backup.backup_bytes(db))
    raw(bad, sql)
    before = db.state()
    with pytest.raises(DomainError):
        backup.restore(db, bad.read_bytes(), tmp_path / "b")
    assert notes(db) == ["precious"] and db.state() == before


def test_restore_rejects_garbage_truncated_empty_and_oversized(db, tmp_path, monkeypatch):
    good = backup.backup_bytes(db)
    empty = tmp_path / "empty.db"
    raw(empty, "PRAGMA user_version = 1")
    for content in (b"hello", good[:5000], empty.read_bytes()):
        with pytest.raises(DomainError):
            backup.restore(db, content, tmp_path / "b")
    monkeypatch.setattr(backup, "MAX_BYTES", 10)
    with pytest.raises(ValidationError):
        backup.restore(db, good, tmp_path / "b")


def test_restore_accepts_wal_backup_without_changing_journal(db, tmp_path):
    copy = tmp_path / "wal.db"
    copy.write_bytes(backup.backup_bytes(db))
    raw(copy, "PRAGMA journal_mode = WAL")
    backup.restore(db, copy.read_bytes(), tmp_path / "b")
    assert raw(db.path, "PRAGMA journal_mode")[0][0] == "delete"


def test_fault_during_restore_copy_leaves_live_data_intact(db, tmp_path, monkeypatch):
    content = backup.backup_bytes(db)
    add_entry(db, note="live")

    def copy(source, target):
        if target != db.path:
            return engine.copy_database(source, target)
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:

            def fail(*_):
                raise OSError("disk went away")

            src.backup(dst, pages=1, progress=fail)

    monkeypatch.setattr(backup, "copy_database", copy)
    with pytest.raises(OSError, match="disk went away"):
        backup.restore(db, content, tmp_path / "b")
    assert notes(db) == ["live"]


def test_restore_while_writing_loses_nothing_after_it(db, tmp_path):
    add_entry(db, note="base")
    content = backup.backup_bytes(db)
    unexpected = []

    def worker(i):
        try:
            add_entry(db, note=f"w{i}")
        except ConflictError:
            pass
        except Exception as error:  # noqa: BLE001
            unexpected.append(error)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(15)]
    for t in threads:
        t.start()
    backup.restore(db, content, tmp_path / "b")
    for t in threads:
        t.join()
    assert not unexpected
    assert "base" in notes(db)
    assert raw(db.path, "PRAGMA integrity_check") == [("ok",)]


def test_second_process_cannot_take_the_lock(tmp_path):
    with lock.data_dir_lock(tmp_path), pytest.raises(ConflictError), lock.data_dir_lock(tmp_path):
        pass
