"""Automatic backups: soon after every change, when the app stops, and one kept per day.

Two series, each with its own rotation, and nothing else is ever deleted:
- `finn_book-auto-YYYYMMDD.db`: the first state of each day, the long history.
- `finn_book-recente-*.db`: the state after changes. Besides the newest copies, rotation keeps each day's
  fullest and the last one of each book, so neither a mass deletion nor starting over evicts the good ones.
"""

import logging
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from finn_book.db.contents import Contents, digest, oldest_first, peek
from finn_book.db.engine import Database, read_contents
from finn_book.domain import dates
from finn_book.domain.errors import ConflictError
from finn_book.services import backup

log = logging.getLogger(__name__)
KEEP_DAYS = 30
KEEP_MONTHS = 12
KEEP_RECENT = 30
KEEP_BOOKS = 20
KEEP_DROPS = 20
CHECK_EVERY_SECONDS = 30
STALE_AFTER_SECONDS = 120
STOP_WAIT_SECONDS = 20
RECENT = "recente"
ADVICE = "Baixe um backup em Configurações antes de fechar o app."
# Only names this module wrote are ever rotated.
_DAILY = re.compile(r"finn_book-auto-([0-9]{4})([0-9]{2})([0-9]{2})\.db")
_RECENT = re.compile(rf"finn_book-{RECENT}-([0-9]{{8}})-[0-9]{{6}}-[0-9]{{6}}\.db")
FileKey = tuple[int, int, int]
LiveKey = tuple[FileKey, FileKey | None]


def dated(directory: Path) -> dict[date, Path]:
    found: dict[date, Path] = {}
    if not directory.is_dir():
        return found
    for path in directory.iterdir():
        if match := _DAILY.fullmatch(path.name):
            try:
                found[date(int(match[1]), int(match[2]), int(match[3]))] = path
            except ValueError:
                continue
    return found


def recent(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return [path for path in directory.iterdir() if _RECENT.fullmatch(path.name)]


def latest(directory: Path) -> date | None:
    return max(dated(directory), default=None)


def newest(directory: Path) -> Path | None:
    written = oldest_first([*recent(directory), *dated(directory).values()])
    return written[-1] if written else None


def run_daily(db: Database, directory: Path, today: date | None = None) -> Path | None:
    day = today or dates.today()
    if day in dated(directory):
        return None
    made = backup.create_backup(db, directory, filename=f"finn_book-auto-{day:%Y%m%d}.db")
    _rotate_daily(directory, day)  # only once the new one is safely written
    return made


def _rotate_daily(directory: Path, just_made: date) -> None:
    files = dated(directory)
    ordered = sorted(files, reverse=True)
    keep = {just_made, *ordered[:KEEP_DAYS]}
    first_of_month = {(day.year, day.month): day for day in ordered}
    keep.update(first_of_month[month] for month in sorted(first_of_month, reverse=True)[:KEEP_MONTHS])
    for day, path in files.items():
        if day not in keep:
            path.unlink(missing_ok=True)


def _file_key(path: Path) -> FileKey | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns, found.st_size


def _live_key(path: Path) -> LiveKey | None:
    """Changes with a commit, including one that only reached a WAL.

    Never open the live file to look: closing any descriptor of it drops SQLite's locks in this process.
    """
    main = _file_key(path)
    return (main, _file_key(path.with_name(f"{path.name}-wal"))) if main else None


def _around_drops(oldest_to_newest: list[tuple[Path, Contents]]) -> set[Path]:
    """Both ends of the biggest falls in record count.

    The low end is kept too: without it a fall would vanish once the copies between were rotated away.
    """
    falls: list[tuple[int, int, Path, Path]] = []  # size, position, top, bottom
    if not oldest_to_newest:
        return set()
    top = bottom = oldest_to_newest[0]
    for position, item in enumerate(oldest_to_newest):
        if item[1].records > bottom[1].records:  # rising: whatever fall there was has ended
            if bottom[1].records < top[1].records:
                falls.append((top[1].records - bottom[1].records, position, top[0], bottom[0]))
            top = bottom = item
        elif item[1].records < bottom[1].records:
            bottom = item
        elif bottom[1].records == top[1].records:
            top = bottom = item  # level before any fall: the newest of equals is the one to keep
    if bottom[1].records < top[1].records:
        falls.append((top[1].records - bottom[1].records, len(oldest_to_newest), top[0], bottom[0]))
    biggest = sorted(falls, key=lambda fall: fall[:2], reverse=True)[:KEEP_DROPS]
    return {path for fall in biggest for path in fall[2:]}


class AutoBackup:
    def __init__(self, db: Database, directory: Path) -> None:
        self._db = db
        self._directory = directory
        self._working = threading.Lock()
        self._thread: threading.Thread | None = None
        # The live file as it was when last known to be in a restorable backup, and that backup.
        self._covered: tuple[LiveKey, str, Path] | None = None
        self._attempt_since: float | None = None
        self._behind_since: float | None = None
        self._error: str | None = None
        self._looked_at: dict[tuple[Path, FileKey], Contents | None] = {}
        self.saved_on_stop: bool | None = None

    def tick(self, *, certain: bool = False) -> bool:
        """Make sure the current data is in a backup. Never raises: failures are logged and reported.

        `certain` compares contents even if the file looks untouched.
        """
        if not self._working.acquire(timeout=STOP_WAIT_SECONDS):
            self._error = "o backup anterior não terminou"
            return False
        self._attempt_since = time.monotonic()
        try:
            run_daily(self._db, self._directory)
            self._cover(certain)
        except Exception as error:
            log.exception("automatic backup failed; will retry")
            self._error = str(error) or type(error).__name__
            return False
        else:
            self._error = None
            self._behind_since = None
            return True
        finally:
            self._attempt_since = None
            self._working.release()

    def _cover(self, certain: bool) -> None:
        # Taken before copying: a change made during the copy leaves the file looking changed, so it is redone.
        live = _live_key(self._db.path)
        if live is None:
            raise ConflictError("o banco não está mais no lugar")
        # The token catches a commit too quick for the file's timestamp.
        token = self._db.state().token
        covered = self._covered
        if not certain and covered and covered[:2] == (live, token) and covered[2].exists():
            return

        previous = newest(self._directory)
        made = backup.create_backup(self._db, self._directory, RECENT)
        verified = False
        try:
            # Read back: a backup counts only if restore would accept it.
            verified = read_contents(made) is not None
        finally:
            if not verified:  # refused or impossible to check: either way it must not pile up and evict good ones
                made.unlink(missing_ok=True)
        if not verified:
            raise ConflictError("a cópia dos dados atuais não passaria na restauração")
        if previous and self._same_and_sound(previous, made):
            made.unlink(missing_ok=True)
            self._covered = (live, token, previous)
            return
        self._covered = (live, token, made)
        self._rotate_recent(made)

    def _same_and_sound(self, previous: Path, made: Path) -> bool:
        if not (stored := digest(previous)) or stored != digest(made):
            return False
        try:
            return read_contents(previous) is not None
        except ConflictError:
            return False  # unverifiable: keep the copy that was verified

    def _peek(self, path: Path) -> Contents | None:
        key = _file_key(path)
        if key is None:
            return None
        if (path, key) not in self._looked_at:
            self._looked_at[path, key] = peek(path)
        return self._looked_at[path, key]

    def _rotate_recent(self, just_made: Path) -> None:
        known: list[tuple[Path, Contents]] = []
        for path in reversed(oldest_first(recent(self._directory))):
            # What cannot be read is left alone: it may be from a newer version.
            if (found := self._peek(path)) and not found.from_newer_version:
                known.append((path, found))

        keep = {just_made, *(path for path, _ in known[:KEEP_RECENT])}
        fullest: dict[str, tuple[Path, int]] = {}  # per day; of equals, the newest
        last_of_book: dict[str, Path] = {}
        for path, found in known:
            match = _RECENT.fullmatch(path.name)
            day = match[1] if match else ""
            if day not in fullest or found.records > fullest[day][1]:
                fullest[day] = (path, found.records)
            last_of_book.setdefault(found.epoch, path)
        keep.update(path for path, _ in [fullest[day] for day in sorted(fullest, reverse=True)[:KEEP_DAYS]])
        keep.update(list(last_of_book.values())[:KEEP_BOOKS])
        keep.update(_around_drops(known[::-1]))
        for path, _ in known:
            if path not in keep:
                path.unlink(missing_ok=True)

    def problem(self) -> str | None:
        """What the user needs to be told. Never waits for the database, which a stuck backup may be holding."""
        live = _live_key(self._db.path)
        if live is None:
            return "O banco sumiu do lugar, então não há como fazer backup. Pare o app e inicie de novo para recuperar."
        if error := self._error:
            return f"O backup automático falhou ({error}). O que você digitar pode se perder. {ADVICE}"
        if self._thread and not self._thread.is_alive():
            return f"O backup automático parou. Reinicie o app. {ADVICE}"
        now = time.monotonic()
        covered, attempt = self._covered, self._attempt_since
        if covered and covered[0] == live:
            self._behind_since = None
            waiting = attempt
        else:
            if self._behind_since is None:
                self._behind_since = now
            waiting = self._behind_since
        if waiting is not None and now - waiting > STALE_AFTER_SECONDS:
            return f"O backup automático está atrasado: as últimas mudanças ainda não têm cópia. {ADVICE}"
        return None

    @contextmanager
    def running(self) -> Iterator[threading.Event]:
        """Yields an event that is set after the first attempt. Leaving makes a last backup."""
        stop, attempted = threading.Event(), threading.Event()

        def loop() -> None:
            while True:
                self.tick()
                attempted.set()
                if stop.wait(CHECK_EVERY_SECONDS):
                    return

        self._thread = threading.Thread(target=loop, name="autobackup", daemon=True)
        self._thread.start()
        try:
            yield attempted
        finally:
            stop.set()
            self._thread.join(timeout=15)
            self._thread = None
            self.saved_on_stop = self.tick(certain=True)
