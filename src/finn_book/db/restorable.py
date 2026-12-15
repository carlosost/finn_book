"""The one definition of "can be restored", used by restore, by the read-back of every backup and by suggestions."""

import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from alembic.util import CommandError
from sqlalchemy import Column, Date, String
from sqlalchemy.exc import SQLAlchemyError

from finn_book.db import migrate
from finn_book.db.models import Base
from finn_book.domain.dates import MAX_DATE, MIN_DATE, parse_date
from finn_book.domain.errors import ValidationError
from finn_book.domain.positions import Side, Split, Trade, replay

MAX_COUNTER = 2**52
# These say something about the disk, not about the backup being checked.
_ENVIRONMENT = {sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN}
Schema = frozenset[tuple[str, str, str]]


def _schema(connection: sqlite3.Connection) -> Schema:
    rows = connection.execute("SELECT type, name, coalesce(sql, '') FROM sqlite_master").fetchall()
    # ANALYZE adds sqlite_stat tables: statistics, not structure.
    return frozenset(
        (kind, name, " ".join(sql.split())) for kind, name, sql in rows if not name.startswith("sqlite_stat")
    )


@contextmanager
def scratch_dir(fallback: Path, *, only_fallback: bool = False) -> Iterator[Path]:
    """The system's temp folder, or `fallback` when that cannot be used."""
    try:
        made = TemporaryDirectory(prefix=".mybudget-", dir=fallback if only_fallback else None)
    except OSError:
        made = TemporaryDirectory(prefix=".mybudget-", dir=fallback)
    with made as name:
        yield Path(name)


_reference: dict[str, Schema] = {}


def _expected_schema(fallback: Path) -> Schema:
    if "head" not in _reference:
        with scratch_dir(fallback) as scratch:
            reference = scratch / "reference.db"
            migrate.upgrade(reference)
            with closing(sqlite3.connect(reference)) as connection:
                _reference["head"] = _schema(connection)
    return _reference["head"]


def prepare(candidate: Path) -> None:
    """Validate a private copy, upgrading it in place. Raises a DomainError if it cannot be restored."""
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

        with closing(sqlite3.connect(candidate)) as connection:
            if _schema(connection) != _expected_schema(candidate.parent):
                raise ValidationError("A estrutura do backup não é a esperada.")
            _check_values(connection)
            _check_positions(connection)
    except (sqlite3.Error, SQLAlchemyError, CommandError, UnicodeError, ValueError, TypeError, OverflowError) as error:
        original = getattr(error, "orig", error)
        if (getattr(original, "sqlite_errorcode", None) or 0) & 0xFF in _ENVIRONMENT:
            raise migrate.explain(original, candidate) from error
        raise ValidationError("O backup está danificado ou incompleto.") from error


def _check_values(connection: sqlite3.Connection) -> None:
    """integrity_check says the file is sound; this says the app can work with what is in it."""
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
    if connection.execute("SELECT count(*) FROM meta WHERE id = 1").fetchone()[0] != 1:
        raise ValidationError("O backup está incompleto.")
    if connection.execute(
        "SELECT 1 FROM sqlite_sequence WHERE typeof(seq) != 'integer' OR seq NOT BETWEEN 0 AND ? LIMIT 1",
        (MAX_COUNTER,),
    ).fetchone():
        raise ValidationError("O backup tem contadores inválidos.")


def _rule(column: Column[Any]) -> str:
    name = column.name
    if isinstance(column.type, Date):
        return f"typeof({name}) = 'text' AND {name} BETWEEN '{MIN_DATE}' AND '{MAX_DATE}' AND date({name}) IS {name}"
    if isinstance(column.type, String):
        return f"typeof({name}) = 'text'"
    if name in ("revision", "version", "id") or name.endswith("_id"):
        return f"typeof({name}) = 'integer' AND {name} BETWEEN 0 AND {MAX_COUNTER}"
    return f"typeof({name}) = 'integer'"


def _check_positions(connection: sqlite3.Connection) -> None:
    trades: dict[int, list[Trade]] = defaultdict(list)
    splits: dict[int, list[Split]] = defaultdict(list)
    query = "SELECT asset_id, id, date, side, quantity, price_e6 FROM trade"
    for asset, row_id, day, side, quantity, price in connection.execute(query):
        trades[asset].append(Trade(row_id, parse_date(day), Side(side), quantity, price))
    query = "SELECT asset_id, ex_date, numerator, denominator, cash_in_lieu_cents FROM split"
    for asset, day, numerator, denominator, cents in connection.execute(query):
        splits[asset].append(Split(parse_date(day), numerator, denominator, cents))
    for asset, own in trades.items():
        replay(own, splits[asset])
