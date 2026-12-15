"""One backup a day while the app runs, keeping recent days and a year of months."""

import logging
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from finn_book.db.engine import Database
from finn_book.domain import dates
from finn_book.services import backup

log = logging.getLogger(__name__)
KEEP_DAYS = 30
KEEP_MONTHS = 12
CHECK_EVERY_SECONDS = 600
# Only names this module wrote are ever rotated.
_NAME = re.compile(r"finn_book-auto-([0-9]{4})([0-9]{2})([0-9]{2})\.db")


def dated(directory: Path) -> dict[date, Path]:
    found: dict[date, Path] = {}
    if not directory.is_dir():
        return found
    for path in directory.iterdir():
        if match := _NAME.fullmatch(path.name):
            try:
                found[date(int(match[1]), int(match[2]), int(match[3]))] = path
            except ValueError:
                continue
    return found


def latest(directory: Path) -> date | None:
    return max(dated(directory), default=None)


def run_daily(db: Database, directory: Path, today: date | None = None) -> Path | None:
    day = today or dates.today()
    if day in dated(directory):
        return None
    made = backup.create_backup(db, directory, filename=f"finn_book-auto-{day:%Y%m%d}.db")
    _rotate(directory)  # only once the new one is safely written
    return made


def _rotate(directory: Path) -> None:
    files = dated(directory)
    newest_first = sorted(files, reverse=True)
    keep = set(newest_first[:KEEP_DAYS])
    first_of_month = {(day.year, day.month): day for day in newest_first}
    keep.update(first_of_month[month] for month in sorted(first_of_month, reverse=True)[:KEEP_MONTHS])
    for day, path in files.items():
        if day not in keep:
            path.unlink(missing_ok=True)


@contextmanager
def running(db: Database, directory: Path) -> Iterator[threading.Event]:
    """Yields an event that is set after the first attempt."""
    stop, attempted = threading.Event(), threading.Event()

    def loop() -> None:
        while True:
            try:
                run_daily(db, directory)
            except Exception:
                log.exception("automatic backup failed; will retry")
            attempted.set()
            if stop.wait(CHECK_EVERY_SECONDS):
                return

    thread = threading.Thread(target=loop, name="autobackup", daemon=True)
    thread.start()
    try:
        yield attempted
    finally:
        stop.set()
        thread.join(timeout=15)
