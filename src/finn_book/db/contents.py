"""A cheap look at what a database or backup file holds, and the order backups were written in."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from finn_book.db import migrate
from finn_book.domain.dates import TIMEZONE, format_date

_HEADER = b"SQLite format 3\x00"
_USER_VERSION_AT = 60
MAX_SEQUENCE = 100_000_000  # anything above did not come from this app


def sequence(path: Path) -> int:
    """The creation number each backup carries in its own header (user_version).

    Clocks go backwards and copies lose their times; this travels with the file. 0 means unnumbered.
    """
    try:
        with path.open("rb") as handle:
            header = handle.read(_USER_VERSION_AT + 4)
    except OSError:
        return 0
    if not header.startswith(_HEADER) or len(header) < _USER_VERSION_AT + 4:
        return 0
    number = int.from_bytes(header[_USER_VERSION_AT:], "big", signed=True)
    return number if 0 < number < MAX_SEQUENCE else 0


def numbered(path: Path) -> bool:
    """Only files this app named have a number that means anything in this folder."""
    return path.name.startswith("finn_book-") and sequence(path) > 0


def oldest_first(paths: list[Path]) -> list[Path]:
    keyed = []
    for path in paths:
        try:
            number = sequence(path) if numbered(path) else 0
            keyed.append((number, path.stat().st_mtime_ns, path.name, path))
        except OSError:  # rotated away meanwhile
            continue
    return [item[-1] for item in sorted(keyed)]


def _plural(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


@dataclass(frozen=True)
class Contents:
    saved_at: datetime
    epoch: str
    entries: int
    trades: int
    has_opening: bool
    last_record: date | None
    from_newer_version: bool

    @property
    def records(self) -> int:
        return self.entries + self.trades + int(self.has_opening)

    @property
    def summary(self) -> str:
        if self.from_newer_version:
            return "feito por uma versão mais nova do app (atualize para usá-lo)"
        if not self.records:
            return "VAZIO (nenhum lançamento, operação ou saldo inicial)"
        parts = [_plural(self.entries, "lançamento", "lançamentos"), _plural(self.trades, "operação", "operações")]
        if self.has_opening:
            parts.append("saldo inicial")
        if self.last_record:
            parts.append(f"registro mais recente de {format_date(self.last_record)}")
        return ", ".join(parts)


def peek(path: Path) -> Contents | None:
    """What it says it holds, without proving it restorable. None when unreadable."""
    try:
        saved_at = datetime.fromtimestamp(path.stat().st_mtime, TIMEZONE)
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as connection:
            one = connection.execute
            if one("PRAGMA application_id").fetchone()[0] != migrate.APPLICATION_ID:
                return None
            versions = {row[0] for row in one("SELECT version_num FROM alembic_version")}
            if versions and not versions <= migrate.known_revisions():
                return Contents(saved_at, "", 0, 0, False, None, True)
            epoch = one("SELECT epoch FROM meta WHERE id = 1").fetchone()[0]
            entries, last_entry = one("SELECT count(*), max(date) FROM entry").fetchone()
            trades, last_trade = one("SELECT count(*), max(date) FROM trade").fetchone()
            # Absent from backups made before migration 0002.
            has_table = one("SELECT 1 FROM sqlite_master WHERE name = 'cash_opening'").fetchone()
            opening = bool(has_table and one("SELECT 1 FROM cash_opening").fetchone())
            last = max((day for day in (last_entry, last_trade) if day), default=None)
            last_record = date.fromisoformat(last) if last else None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return None
    return Contents(saved_at, str(epoch), entries, trades, opening, last_record, False)


def digest(path: Path) -> str | None:
    """Fingerprint of everything stored, for telling whether two files hold the same data."""

    found = hashlib.sha256()
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as connection:
            for line in connection.iterdump():
                found.update(line.encode() + b"\n")
    except (sqlite3.Error, OSError, ValueError):
        return None
    return found.hexdigest()
