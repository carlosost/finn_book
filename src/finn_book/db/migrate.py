"""Schema migrations on their own connection."""

import os
import shlex
import sqlite3
import sys
import threading
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from finn_book.db.connection import connect_existing, make_engine
from finn_book.domain.errors import ConflictError, DomainError

APPLICATION_ID = 0x46494E4E  # "FINN"
MIGRATIONS = Path(__file__).parent / "migrations"


class SchemaError(DomainError):
    pass


class UnreadableError(SchemaError):
    """Missing, empty, damaged or not ours: the only cases where replacing the file is the cure."""


class MigrationError(SchemaError):
    """The file is sound but cannot be upgraded. Restore and new may set it aside."""


# Corrupt, not a database, or unreadable format. Busy, locked, full, read-only and I/O errors are NOT damage.
_DAMAGE_CODES = {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR, sqlite3.SQLITE_FORMAT}
_BUSY_CODES = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}


def cli_command(data_dir: Path, *args: str) -> str:
    """A command the user can paste, aimed at this very data directory."""
    program = os.environ.get("FINN_COMMAND") or f"{shlex.quote(sys.executable)} -m finn_book"
    return f"{program} {shlex.join(['--data-dir', str(data_dir), *args])}"


def unreadable(path: Path, problem: str) -> UnreadableError:
    return UnreadableError(
        f"{path}: {problem} Nada foi alterado.\n"
        f"Para voltar a outro backup: {cli_command(path.parent, 'restore', 'ARQUIVO.db', '--yes')}\n"
        f"Para começar do zero (o arquivo atual é guardado): {cli_command(path.parent, 'new', '--yes')}"
    )


def explain(error: Exception, path: Path) -> DomainError:
    """Turn a SQLite failure into the right kind of refusal."""
    # sqlite3 reports undecodable text as an OperationalError with no error code.
    if isinstance(error, UnicodeError) or "Could not decode" in str(error):
        return unreadable(path, "o banco está danificado.")
    code = getattr(error, "sqlite_errorcode", None)
    primary = code & 0xFF if code is not None else None
    if primary in _BUSY_CODES:
        return ConflictError("O banco está em uso por outro programa. Feche-o e tente de novo. Nada foi alterado.")
    if primary in _DAMAGE_CODES:
        return unreadable(path, "o banco está danificado ou não é SQLite.")
    return ConflictError(f"Não foi possível acessar {path} ({error}). Nada foi alterado.")


def _config(scripts: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(scripts).replace("%", "%%"))
    return config


def head(scripts: Path = MIGRATIONS) -> str | None:
    return ScriptDirectory.from_config(_config(scripts)).get_current_head()


def needs_upgrade(path: Path, scripts: Path = MIGRATIONS) -> bool:
    engine = make_engine(path, foreign_keys=False)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision() != head(scripts)
    finally:
        engine.dispose()


def check_is_ours(path: Path, scripts: Path = MIGRATIONS) -> None:
    """Refuse files that are damaged, foreign, or written by a newer version."""
    if path.exists() and path.stat().st_size == 0:
        raise unreadable(path, "o arquivo está vazio, os dados podem ter se perdido.")
    try:
        connection = connect_existing(path, timeout=2)
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
            if not tables:
                raise unreadable(path, "o banco não tem tabelas, os dados podem ter se perdido.")
            app_id = connection.execute("PRAGMA application_id").fetchone()[0]
            if app_id != APPLICATION_ID or "alembic_version" not in tables:
                raise unreadable(path, "este arquivo não é um banco de dados do MyBudget.")
            stored = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
            if not stored:
                raise unreadable(path, "o banco não informa a versão.")
            # Before any integrity check: a newer schema can fail ours without being damaged.
            if not stored <= known_revisions(scripts):
                raise SchemaError(
                    "O banco foi criado por uma versão mais nova ou desconhecida do MyBudget. "
                    "Atualize o app. Nada foi alterado."
                )
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise unreadable(path, "o banco está danificado.")
        finally:
            connection.close()
    except (sqlite3.Error, UnicodeError) as error:
        raise explain(error, path) from error


def known_revisions(scripts: Path = MIGRATIONS) -> set[str]:
    return {script.revision for script in ScriptDirectory.from_config(_config(scripts)).walk_revisions()}


# Alembic keeps its context in module globals, so one upgrade at a time.
_UPGRADING = threading.RLock()


def upgrade(path: Path, scripts: Path = MIGRATIONS) -> None:
    # Rebuilding a parent table with foreign keys on would cascade into, or be blocked by, its children.
    # The pragma is ignored inside a transaction, so it has to be set when the connection opens.
    path.touch(mode=0o600, exist_ok=True)
    engine = make_engine(path, foreign_keys=False)
    try:
        with (
            _UPGRADING,
            engine.connect().execution_options(sqlite_begin="EXCLUSIVE") as connection,
            connection.begin(),
        ):
            config = _config(scripts)
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            if connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
                restore = cli_command(path.parent, "restore", "ARQUIVO.db", "--yes")
                raise MigrationError(
                    "A migração deixaria referências inválidas e foi desfeita. Nada foi alterado.\n"
                    f"Para voltar a um backup (o banco atual é guardado): {restore}"
                )
    finally:
        engine.dispose()
