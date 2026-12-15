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

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from finn_book.db import migrate, restorable
from finn_book.db.connection import connect_existing, make_engine
from finn_book.db.contents import MAX_SEQUENCE, Contents, numbered, oldest_first, peek, sequence
from finn_book.db.models import Meta
from finn_book.domain.dates import TIMEZONE
from finn_book.domain.errors import ConflictError, ValidationError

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
        number = min(
            max((sequence(item) for item in target.parent.glob("finn_book-*.db")), default=0) + 1, MAX_SEQUENCE
        )
        with closing(sqlite3.connect(partial)) as connection:
            connection.execute(f"PRAGMA user_version = {number:d}")
        partial.chmod(0o600)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def read_contents(path: Path) -> Contents | None:
    """What a file holds, if restore would accept it.

    None means refused. ConflictError means it could not be checked, which says nothing about the file.
    """
    try:
        return _verify(path, beside=False)
    except ConflictError:
        return _verify(path, beside=True)  # the temp folder may be full or read-only; the file's own folder is not


def _verify(path: Path, *, beside: bool) -> Contents | None:
    try:
        with restorable.scratch_dir(path.parent, only_fallback=beside) as scratch:
            copy = scratch / "copy.db"
            copy_database(path, copy)
            restorable.prepare(copy)
    except (migrate.SchemaError, ValidationError):
        return None
    except (OSError, sqlite3.Error, DBAPIError) as error:
        raise ConflictError(f"Não foi possível verificar {path.name} ({error}).") from error
    return peek(path)


def backup_name(label: str) -> str:
    return f"finn_book-{label}-{datetime.now(TIMEZONE):%Y%m%d-%H%M%S-%f}.db"


def _used_marker(path: Path) -> Path:
    return path.with_name(".initialized")


def mark_used(path: Path) -> None:
    _used_marker(path).touch(mode=0o600, exist_ok=True)


def _backups(path: Path) -> list[Path]:
    return oldest_first(list((path.parent / "backups").glob("*.db")))


def _unlistable(folder: Path) -> bool:
    """There but unreadable: what it holds is unknown, which is not the same as empty."""
    return folder.is_dir() and not os.access(folder, os.R_OK | os.X_OK)


def was_used(path: Path) -> bool:
    sidecars = any(path.with_name(f"{path.name}{suffix}").exists() for suffix in SIDECARS)
    return _used_marker(path).exists() or sidecars or bool(_backups(path)) or _unlistable(path.parent / "backups")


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


LISTED_BACKUPS = 5


class BackupChoice(NamedTuple):
    suggested: Path | None
    fullest: Path | None  # only when it has more records than the suggested one
    warnings: list[str]
    listing: list[str]


def _listing(
    found: list[tuple[Path, Contents]],
    chosen: tuple[Path, Contents] | None,
    fullest: tuple[Path, Contents] | None,
    refused: set[Path],
    unreadable: int,
) -> list[str]:
    shown = found[:LISTED_BACKUPS]
    for extra in (chosen, fullest):
        if extra and extra not in shown:
            shown.append(extra)
    lines = ["O que há em cada backup, do mais novo ao mais antigo (> é o sugerido):"] if shown else []
    for item, seen in shown:
        mark = ">" if chosen and item == chosen[0] else " "
        note = " (NÃO restaurável)" if item in refused else ""
        lines.append(f"  {mark} {seen.saved_at:%d/%m/%Y %H:%M}  {seen.summary}{note}  [{item.name}]")
    if unreadable:
        lines.append(f"({unreadable} arquivo(s) de backup ilegível(is) ignorado(s).)")
    return lines


def _doubts(
    usable: list[tuple[Path, Contents]], chosen: tuple[Path, Contents] | None, unchecked: set[Path]
) -> list[str]:
    doubts = []
    if unchecked:
        doubts.append("ATENÇÃO: não consegui verificar o backup sugerido. A restauração confere antes de trocar.")
    if chosen:
        # A file brought from elsewhere has no sequence number, so it sorts as old whatever it holds.
        later = [
            (item, seen)
            for item, seen in usable
            if (seen.saved_at - chosen[1].saved_at).total_seconds() > (60 if numbered(item) else 0)
        ]
        if later:
            item, seen = max(later, key=lambda pair: pair[1].saved_at)
            doubts.append(
                f"ATENÇÃO: [{item.name}] tem data mais recente que o sugerido ({seen.summary}). "
                "Pode ser uma cópia trazida de fora: confira qual é a certa."
            )
    return doubts


def backup_options(path: Path) -> BackupChoice:
    """Which backup to suggest: the newest with records that restore would accept.

    Every file gets a cheap look, so a fuller one is noticed however old. Only candidates are fully validated.
    """
    found: list[tuple[Path, Contents]] = []
    unreadable = 0
    for item in reversed(restorable_backups(path)):
        if seen := peek(item):
            found.append((item, seen))
        else:
            unreadable += 1

    usable = [(item, seen) for item, seen in found if not seen.from_newer_version]
    refused: set[Path] = set()
    unchecked: set[Path] = set()

    def first_restorable(candidates: list[tuple[Path, Contents]]) -> tuple[Path, Contents] | None:
        for item, seen in candidates:
            if item in refused:
                continue
            try:
                if read_contents(item):
                    return item, seen
            except ConflictError:
                unchecked.add(item)  # still offered: restore validates before replacing anything
                return item, seen
            refused.add(item)
        return None

    chosen = first_restorable([pair for pair in usable if pair[1].records]) or first_restorable(usable)
    fullest = None
    if chosen:
        fuller = sorted((p for p in usable if p[1].records > chosen[1].records), key=lambda pair: -pair[1].records)
        fullest = first_restorable(fuller)

    warnings = []
    newer = next((index for index, pair in enumerate(found) if pair[1].from_newer_version), None)
    if newer is not None and (chosen is None or newer < found.index(chosen)):
        warnings.append(
            "ATENÇÃO: o backup mais novo foi feito por uma versão mais nova do app. Atualize antes de restaurar."
        )
    warnings.extend(_doubts(usable, chosen, unchecked))
    if fullest:
        warnings.append(
            "ATENÇÃO: há backup mais antigo com mais registros que o sugerido. Confira a lista antes de restaurar."
        )

    listing = _listing(found, chosen, fullest, refused, unreadable)
    return BackupChoice(chosen[0] if chosen else None, fullest[0] if fullest else None, warnings, listing)


def _recovery(path: Path) -> list[str]:
    folder = path.parent / "backups"
    if _unlistable(folder):
        return [f"Não consigo ler a pasta {folder}. Pode haver backups nela: corrija a permissão e tente de novo."]
    choice = backup_options(path)
    lines = list(choice.warnings)
    if choice.suggested:
        remedy = migrate.cli_command(path.parent, "restore", str(choice.suggested), "--yes")
        lines.append(f"Para restaurar o backup sugerido: {remedy}")
    else:
        remedy = migrate.cli_command(path.parent, "restore", "ARQUIVO.db", "--yes")
        lines.append(f"Não há backup comum em {path.parent / 'backups'}. Se tiver um em outro lugar: {remedy}")
    if choice.fullest:
        other = migrate.cli_command(path.parent, "restore", str(choice.fullest), "--yes")
        lines.append(f"Ou, para restaurar o que tem mais registros: {other}")
    return [*lines, *choice.listing]


def _missing(path: Path) -> str:
    lines = [f"O banco {path} sumiu, e esta pasta já foi usada. Nada foi criado.", *_recovery(path)]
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
        try:
            migrate.check_is_ours(path, scripts)
        except migrate.UnreadableError as error:
            raise migrate.UnreadableError("\n".join([str(error), *_recovery(path)])) from error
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

    def token_soon(self, timeout: float = 1.0) -> str | None:
        """The state token, or None if the database stays busy, as behind a slow backup."""
        if not self._gate.acquire(timeout=timeout):
            return None
        try:
            with Session(self._engine) as session:
                meta = session.get_one(Meta, 1)
                return State(meta.epoch, meta.revision).token
        finally:
            self._gate.release()

    def state(self) -> State:
        with self.read() as session:
            meta = session.get_one(Meta, 1)
            return State(meta.epoch, meta.revision)
