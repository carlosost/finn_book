"""Schema migrations on their own connection."""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from finn_book.db.connection import make_engine
from finn_book.domain.errors import DomainError

APPLICATION_ID = 0x46494E4E  # "FINN"
MIGRATIONS = Path(__file__).parent / "migrations"


class SchemaError(DomainError):
    pass


DAMAGED = (
    "O banco de dados está danificado ou não é SQLite. Nada foi alterado. "
    "Para voltar a um backup: make restore FILE=arquivo.db"
)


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
    try:
        connection = sqlite3.connect(path)
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
            if not tables:
                return
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise SchemaError(DAMAGED)
            app_id = connection.execute("PRAGMA application_id").fetchone()[0]
            if app_id != APPLICATION_ID or "alembic_version" not in tables:
                raise SchemaError("Este arquivo não é um banco de dados do MyBudget.")
            stored = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
        finally:
            connection.close()
    except (sqlite3.Error, UnicodeError) as error:
        raise SchemaError(DAMAGED) from error

    known = {script.revision for script in ScriptDirectory.from_config(_config(scripts)).walk_revisions()}
    if not stored or not stored <= known:
        raise SchemaError("O banco foi criado por uma versão mais nova ou desconhecida do MyBudget.")


def upgrade(path: Path, scripts: Path = MIGRATIONS) -> None:
    # Rebuilding a parent table with foreign keys on would cascade into, or be blocked by, its children.
    # The pragma is ignored inside a transaction, so it has to be set when the connection opens.
    engine = make_engine(path, foreign_keys=False)
    try:
        with engine.connect().execution_options(sqlite_begin="EXCLUSIVE") as connection, connection.begin():
            config = _config(scripts)
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            if connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
                raise SchemaError("A migração deixaria referências inválidas e foi desfeita.")
    finally:
        engine.dispose()
