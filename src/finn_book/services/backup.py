"""Backup and restore through SQLite's backup API; the live file is never replaced."""

import os
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from finn_book.db import migrate, restorable
from finn_book.db.connection import connect_existing
from finn_book.db.engine import Database, backup_name, copy_database, mark_used, set_journal_aside, snapshot
from finn_book.domain.errors import ConflictError, ValidationError

MAX_BYTES = 50 * 1024 * 1024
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
        with closing(sqlite3.connect(target)) as connection:
            # A number from this folder means nothing wherever the download ends up.
            connection.execute("PRAGMA user_version = 0")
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
        _prepare(candidate)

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
        _prepare(candidate)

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


def _prepare(candidate: Path) -> None:
    restorable.prepare(candidate)
    try:
        with closing(sqlite3.connect(candidate)) as connection:
            # A new epoch inside the candidate makes the copy and the invalidation of open tabs one atomic step.
            connection.execute("UPDATE meta SET epoch = ?, revision = revision + 1 WHERE id = 1", (uuid.uuid4().hex,))
            connection.commit()
    except sqlite3.DatabaseError as error:
        raise ValidationError("O backup está danificado ou incompleto.") from error
