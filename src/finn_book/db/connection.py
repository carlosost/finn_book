"""Engine setup: pysqlite's own transaction handling is switched off in favour of explicit BEGIN."""

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, NullPool, create_engine, event


def connect_existing(path: Path, timeout: float = 10) -> sqlite3.Connection:
    """Plain sqlite3.connect would silently create an empty file where the database went missing."""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True, timeout=timeout, check_same_thread=False)


def make_engine(path: Path, *, foreign_keys: bool = True) -> Engine:
    engine = create_engine(
        "sqlite+pysqlite://",
        creator=lambda: connect_existing(path),
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def configure(connection: Any, _record: Any) -> None:
        connection.isolation_level = None
        connection.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
        connection.execute("PRAGMA trusted_schema = OFF")

    @event.listens_for(engine, "begin")
    def begin(connection: Connection) -> None:
        mode = connection.get_execution_options().get("sqlite_begin", "DEFERRED")
        connection.exec_driver_sql(f"BEGIN {mode}")

    return engine
