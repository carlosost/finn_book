"""Backup and restore through SQLite's backup API; the live file is never replaced."""

import os
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from alembic.util import CommandError
from sqlalchemy import Column, Date, String, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from finn_book.db import migrate
from finn_book.db.connection import connect_existing, make_engine
from finn_book.db.engine import Database, backup_name, copy_database, mark_used, set_journal_aside, snapshot
from finn_book.db.models import Asset, Base
from finn_book.domain.dates import MAX_DATE, MIN_DATE
from finn_book.domain.errors import ConflictError, ValidationError
from finn_book.services.trades import check_timeline

MAX_BYTES = 50 * 1024 * 1024
MAX_COUNTER = 2**52
_HEADER = b"SQLite format 3\x00"


def create_backup(db: Database, directory: Path, label: str = "backup", *, filename: str | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / (filename or backup_name(label))
    migrate.check_is_ours(db.path)
    with db.exclusive():
        snapshot(db.path, target)
    return target


def read_backup(file: Path, scratch_in: Path) -> bytes:
    """What is committed in `file`.

    Always through the backup API: plain bytes miss a WAL, ignore a journal, and tear under a writer.
    """
    with TemporaryDirectory(dir=scratch_in) as scratch:
        settled = Path(scratch) / "settled.db"
        try:
            copy_database(file, settled)
        except migrate.UnreadableError as error:
            # Not its own message, whose commands would target the folder of the file being imported.
            raise ValidationError(
                f"{file} está danificado ou não é um backup do MyBudget. Nada foi alterado."
            ) from error
        return settled.read_bytes() if settled.exists() else b""


def start_over(path: Path, backups_dir: Path) -> Path | None:
    """An empty database, only where there is no readable one. An unreadable file is set aside, never deleted."""
    aside = None
    if path.exists():
        try:
            migrate.check_is_ours(path)
            if migrate.needs_upgrade(path):
                Database.open(path)  # proves it can be used before refusing to replace it
        except (migrate.UnreadableError, migrate.MigrationError):
            aside = _set_aside(path, backups_dir)
    Database.create(path)
    return aside


def _set_aside(path: Path, backups_dir: Path) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    aside = backups_dir / backup_name("ilegivel")
    os.replace(path, aside)
    set_journal_aside(path, paired_with=aside)
    return aside


def backup_bytes(db: Database) -> bytes:
    with TemporaryDirectory(dir=db.path.parent) as scratch:
        target = Path(scratch) / "backup.db"
        with db.exclusive():
            copy_database(db.path, target)
        return target.read_bytes()


def restore(
    db: Database,
    content: bytes,
    backups_dir: Path,
    expected_epoch: str | None = None,
    *,
    max_bytes: int | None = -1,
) -> Path:
    """Replace all data with `content`; returns the safety backup of what was there before.

    `expected_epoch` makes a repeated click fail instead of backing up the data it just restored.
    """
    _check_upload(content, MAX_BYTES if max_bytes == -1 else max_bytes)
    with TemporaryDirectory(dir=db.path.parent) as scratch:
        candidate = Path(scratch) / "candidate.db"
        candidate.write_bytes(content)
        _prepare(candidate, Path(scratch) / "reference.db")

        backups_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        safety = backups_dir / backup_name("antes-de-restaurar")
        with db.exclusive():
            if expected_epoch is not None and _epoch(db.path) != expected_epoch:
                raise ConflictError("Os dados já foram restaurados. Recarregue a página antes de restaurar de novo.")
            snapshot(db.path, safety)
            copy_database(candidate, db.path)
        return safety


def recover(path: Path, content: bytes, backups_dir: Path) -> Path | None:
    """Restore where the database is missing or cannot be opened. What was there is set aside, never deleted."""
    _check_upload(content, None)
    with TemporaryDirectory(dir=path.parent) as scratch:
        candidate = Path(scratch) / "candidate.db"
        candidate.write_bytes(content)
        candidate.chmod(0o600)
        _prepare(candidate, Path(scratch) / "reference.db")

        aside = _set_aside(path, backups_dir) if path.exists() else None
        set_journal_aside(path)
        os.replace(candidate, path)
        mark_used(path)
        return aside


def _check_upload(content: bytes, max_bytes: int | None) -> None:
    if max_bytes is not None and len(content) > max_bytes:
        raise ValidationError(
            f"O arquivo passa de {max_bytes // 1024 // 1024} MB. Use o comando de terminal mostrado em Configurações."
        )
    if not content.startswith(_HEADER):
        raise ValidationError("O arquivo enviado não é um backup do MyBudget.")


def _epoch(path: Path) -> str:
    with closing(connect_existing(path, timeout=1)) as connection:
        return str(connection.execute("SELECT epoch FROM meta WHERE id = 1").fetchone()[0])


def _schema(connection: sqlite3.Connection) -> set[tuple[str, str, str]]:
    rows = connection.execute("SELECT type, name, coalesce(sql, '') FROM sqlite_master").fetchall()
    return {(kind, name, " ".join(sql.split())) for kind, name, sql in rows}


def _prepare(candidate: Path, reference: Path) -> None:
    try:
        with closing(sqlite3.connect(candidate)) as connection:
            connection.execute("PRAGMA trusted_schema = OFF")
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type NOT IN ('table', 'index')").fetchone():
                raise ValidationError("O arquivo contém gatilhos ou views e foi recusado.")
            if not connection.execute("SELECT 1 FROM sqlite_master").fetchone():
                raise ValidationError("O backup está vazio.")
            connection.execute("PRAGMA journal_mode = DELETE")
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValidationError("O backup está danificado.")
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise ValidationError("O backup tem referências inválidas.")

        try:
            migrate.check_is_ours(candidate)
        except migrate.UnreadableError as error:
            # Not its own message: that one offers commands aimed at the temporary copy.
            raise ValidationError("O arquivo está danificado ou não é um backup do MyBudget.") from error
        if migrate.needs_upgrade(candidate):
            migrate.upgrade(candidate)
        migrate.upgrade(reference)

        with closing(sqlite3.connect(candidate)) as connection, closing(sqlite3.connect(reference)) as expected:
            if _schema(connection) != _schema(expected):
                raise ValidationError("A estrutura do backup não é a esperada.")
            # A new epoch inside the candidate makes the copy and the invalidation of open tabs one atomic step.
            changed = connection.execute(
                "UPDATE meta SET epoch = ?, revision = revision + 1 WHERE id = 1", (uuid.uuid4().hex,)
            ).rowcount
            if changed != 1:
                raise ValidationError("O backup está incompleto.")
            connection.commit()
        _check_content(candidate)
    except (sqlite3.Error, SQLAlchemyError, CommandError, UnicodeError, ValueError, TypeError, OverflowError) as error:
        raise ValidationError("O backup está danificado ou incompleto.") from error


def _check_content(candidate: Path) -> None:
    """integrity_check says the file is sound; this says the app can work with what is in it."""
    with closing(sqlite3.connect(candidate)) as connection:
        for table in Base.metadata.sorted_tables:
            for column in table.columns:
                rule = _rule(column)
                if column.nullable:
                    rule = f"({column.name} IS NULL OR ({rule}))"
                # Names come from our own models, never from the file.
                query = f'SELECT 1 FROM "{table.name}" WHERE NOT coalesce(({rule}), 0) LIMIT 1'  # noqa: S608
                if connection.execute(query).fetchone():
                    raise ValidationError(f"O backup tem valores inválidos em {table.name}.{column.name}.")
            connection.execute(f'SELECT * FROM "{table.name}"').fetchall()  # noqa: S608 - decodes every text
        if connection.execute(
            "SELECT 1 FROM sqlite_sequence WHERE typeof(seq) != 'integer' OR seq NOT BETWEEN 0 AND ? LIMIT 1",
            (MAX_COUNTER,),
        ).fetchone():
            raise ValidationError("O backup tem contadores inválidos.")

    engine = make_engine(candidate)
    try:
        with Session(engine) as session:
            for asset_id in session.scalars(select(Asset.id)).all():
                check_timeline(session, asset_id)
    finally:
        engine.dispose()


def _rule(column: Column[Any]) -> str:
    name = column.name
    if isinstance(column.type, Date):
        return f"typeof({name}) = 'text' AND {name} BETWEEN '{MIN_DATE}' AND '{MAX_DATE}' AND date({name}) IS {name}"
    if isinstance(column.type, String):
        return f"typeof({name}) = 'text'"
    if name in ("revision", "version", "id") or name.endswith("_id"):
        return f"typeof({name}) = 'integer' AND {name} BETWEEN 0 AND {MAX_COUNTER}"
    return f"typeof({name}) = 'integer'"
