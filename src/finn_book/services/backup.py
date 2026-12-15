"""Backup and restore through SQLite's backup API; the live file is never replaced."""

import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from finn_book.db import migrate
from finn_book.db.engine import Database, backup_name, copy_database
from finn_book.domain.errors import ValidationError

MAX_BYTES = 20 * 1024 * 1024
_HEADER = b"SQLite format 3\x00"


def create_backup(db: Database, directory: Path, label: str = "backup") -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / backup_name(label)
    with db.exclusive():
        copy_database(db.path, target)
    target.chmod(0o600)
    return target


def backup_bytes(db: Database) -> bytes:
    with TemporaryDirectory(dir=db.path.parent) as scratch:
        target = Path(scratch) / "backup.db"
        with db.exclusive():
            copy_database(db.path, target)
        return target.read_bytes()


def restore(db: Database, content: bytes, backups_dir: Path) -> Path:
    """Replace all data with `content`; returns the safety backup of what was there before."""
    if len(content) > MAX_BYTES:
        raise ValidationError(f"O arquivo passa do limite de {MAX_BYTES // 1024 // 1024} MB.")
    if not content.startswith(_HEADER):
        raise ValidationError("O arquivo enviado não é um backup do MyBudget.")

    with TemporaryDirectory(dir=db.path.parent) as scratch:
        candidate = Path(scratch) / "candidate.db"
        candidate.write_bytes(content)
        _prepare(candidate, Path(scratch) / "reference.db")

        backups_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        safety = backups_dir / backup_name("antes-de-restaurar")
        with db.exclusive():
            copy_database(db.path, safety)
            copy_database(candidate, db.path)
        safety.chmod(0o600)
        return safety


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

        migrate.check_is_ours(candidate)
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
    except sqlite3.DatabaseError as error:
        raise ValidationError("O backup está danificado ou incompleto.") from error
