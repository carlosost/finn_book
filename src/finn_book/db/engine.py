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
from finn_book.db.connection import make_engine
from finn_book.db.models import Meta
from finn_book.domain.dates import TIMEZONE
from finn_book.domain.errors import ConflictError

COPY_DEADLINE = 10.0
BUSY = "O banco está em uso por outro programa. Feche-o e tente de novo."


class State(NamedTuple):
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
        with closing(sqlite3.connect(source, timeout=1)) as src, closing(sqlite3.connect(target, timeout=1)) as dst:
            src.backup(dst, progress=give_up_when_late, sleep=0.1)
    except sqlite3.DatabaseError as error:
        if "locked" in str(error) or "busy" in str(error):
            raise ConflictError(BUSY) from error
        raise migrate.SchemaError(migrate.DAMAGED) from error


def backup_name(label: str) -> str:
    return f"finn_book-{label}-{datetime.now(TIMEZONE):%Y%m%d-%H%M%S-%f}.db"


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
            # Built beside the final name, so an interrupted first run never leaves an empty book behind.
            fresh = path.with_name(f".{path.name}.new")
            fresh.unlink(missing_ok=True)
            fresh.touch(mode=0o600)
            migrate.upgrade(fresh, scripts)
            os.replace(fresh, path)
            return cls(path)
        if path.stat().st_size == 0:
            raise migrate.SchemaError(
                f"{path} existe mas está vazio: os dados podem ter se perdido. "
                "Restaure um backup ou remova o arquivo para começar do zero."
            )
        migrate.check_is_ours(path, scripts)
        if migrate.needs_upgrade(path, scripts):
            backups = path.parent / "backups"
            backups.mkdir(exist_ok=True, mode=0o700)
            copy_database(path, backups / backup_name("antes-da-migracao"))
            migrate.upgrade(path, scripts)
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
