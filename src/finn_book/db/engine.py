"""The one gateway to the database."""

import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from finn_book.db import migrate
from finn_book.db.connection import connect_existing, make_engine
from finn_book.db.models import Meta
from finn_book.domain.dates import TIMEZONE
from finn_book.domain.errors import ConflictError

COPY_DEADLINE = 10.0
SIDECARS = ("-journal", "-wal", "-shm")
BUSY = "O banco está em uso por outro programa. Feche-o e tente de novo."


class State(NamedTuple):
    """Identifies the data a screen was built from."""

    epoch: str
    revision: int

    @property
    def token(self) -> str:
        return f"{self.epoch}:{self.revision}"


def copy_database(source: Path, target: Path) -> None:
    deadline = time.monotonic() + COPY_DEADLINE

    def give_up_when_late(status: int, _remaining: int, _total: int) -> None:
        # `timeout` does not bound backup(), which retries a busy file forever.
        if status != sqlite3.SQLITE_DONE and time.monotonic() > deadline:
            raise ConflictError(BUSY)

    try:
        with closing(connect_existing(source, timeout=1)) as src, closing(sqlite3.connect(target, timeout=1)) as dst:
            src.backup(dst, progress=give_up_when_late, sleep=0.1)
    except sqlite3.Error as error:
        raise migrate.explain(error, source) from error


def snapshot(source: Path, target: Path) -> None:
    """A backup that exists is always a whole one: written under another suffix, then renamed."""
    partial = target.with_name(f".{target.name}.partial")
    partial.unlink(missing_ok=True)
    try:
        copy_database(source, partial)
        partial.chmod(0o600)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def backup_name(label: str) -> str:
    return f"finn_book-{label}-{datetime.now(TIMEZONE):%Y%m%d-%H%M%S-%f}.db"


def _used_marker(path: Path) -> Path:
    return path.with_name(".initialized")


def mark_used(path: Path) -> None:
    _used_marker(path).touch(mode=0o600, exist_ok=True)


def _backups(path: Path) -> list[Path]:
    return sorted((path.parent / "backups").glob("*.db"), key=lambda item: item.stat().st_mtime)


def was_used(path: Path) -> bool:
    sidecars = any(path.with_name(f"{path.name}{suffix}").exists() for suffix in SIDECARS)
    return _used_marker(path).exists() or sidecars or bool(_backups(path))


def set_journal_aside(path: Path, paired_with: Path | None = None) -> None:
    """A journal or WAL must never be applied to another database, nor be parted from its own.

    SQLite finds them by name, so they follow their database to `<name>-journal`, `-wal` and `-shm`.
    """
    for suffix in SIDECARS:
        sidecar = path.with_name(f"{path.name}{suffix}")
        if not sidecar.exists():
            continue
        if paired_with:
            os.replace(sidecar, paired_with.with_name(f"{paired_with.name}{suffix}"))
            continue
        aside = path.parent / "backups"
        aside.mkdir(exist_ok=True, mode=0o700)
        os.replace(sidecar, aside / f"{backup_name('sem-banco')}{suffix}")


# Copies of a state the user chose to leave, or of a file that could not be read.
_NOT_A_REMEDY = ("antes-de-restaurar", "ilegivel", "sem-banco")


def restorable_backups(path: Path) -> list[Path]:
    """Oldest first."""
    return [
        item
        for item in _backups(path)
        if item.stat().st_size and not any(label in item.name for label in _NOT_A_REMEDY)
    ]


def _missing(path: Path) -> str:
    lines = [f"O banco {path} sumiu, e esta pasta já foi usada. Nada foi criado."]
    found = restorable_backups(path)
    if found:
        remedy = migrate.cli_command(path.parent, "restore", str(found[-1]), "--yes")
        lines.append(f"Para restaurar o backup mais recente: {remedy}")
    else:
        remedy = migrate.cli_command(path.parent, "restore", "ARQUIVO.db", "--yes")
        lines.append(f"Não há backup comum em {path.parent / 'backups'}. Se tiver um em outro lugar: {remedy}")
    lines.append(f"Para começar do zero de propósito: {migrate.cli_command(path.parent, 'new', '--yes')}")
    return "\n".join(lines)


class Database:
    """Serialises sessions in this process.

    One user and fast queries make a single lock cheaper to reason about than concurrent
    connections, and it gives restore a moment in which nobody is using the file.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._gate = threading.Lock()
        self._engine = make_engine(path)
        self._writer = self._engine.execution_options(sqlite_begin="IMMEDIATE")

    @classmethod
    def open(cls, path: Path, scripts: Path = migrate.MIGRATIONS) -> "Database":
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not path.exists():
            if was_used(path):
                raise migrate.UnreadableError(_missing(path))
            return cls.create(path, scripts)
        migrate.check_is_ours(path, scripts)
        if migrate.needs_upgrade(path, scripts):
            backups = path.parent / "backups"
            backups.mkdir(exist_ok=True, mode=0o700)
            snapshot(path, backups / backup_name("antes-da-migracao"))
            migrate.upgrade(path, scripts)
        mark_used(path)
        return cls(path)

    @classmethod
    def create(cls, path: Path, scripts: Path = migrate.MIGRATIONS) -> "Database":
        """A new empty database. `open` only does this on a true first run."""
        if path.exists():
            raise ConflictError(f"Já existe um banco em {path}. Nada foi alterado.")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        set_journal_aside(path)
        # Built beside the final name, so an interrupted first run never leaves an empty book behind.
        fresh = path.with_name(f".{path.name}.new")
        fresh.unlink(missing_ok=True)
        fresh.touch(mode=0o600)
        migrate.upgrade(fresh, scripts)
        os.replace(fresh, path)
        mark_used(path)
        return cls(path)

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        with self._gate:
            self._engine.dispose()
            yield

    @contextmanager
    def read(self) -> Iterator[Session]:
        with self._gate, Session(self._engine) as session:
            yield session

    @contextmanager
    def write(self, epoch: str) -> Iterator[Session]:
        """One transaction. `epoch` is the one the caller saw when it read what it is changing."""
        try:
            with self._gate, Session(self._writer) as session, session.begin():
                meta = session.get_one(Meta, 1)
                if meta.epoch != epoch:
                    raise ConflictError(
                        "Os dados foram restaurados depois que esta tela abriu. Recarregue e tente de novo."
                    )
                yield session
                meta.revision += 1
        except IntegrityError as error:
            raise ConflictError("A alteração viola uma regra dos dados e não foi gravada.") from error

    def state(self) -> State:
        with self.read() as session:
            meta = session.get_one(Meta, 1)
            return State(meta.epoch, meta.revision)
