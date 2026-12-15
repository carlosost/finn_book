"""Command line: serve, demo, backup, restore."""

import argparse
import contextlib
import logging
import os
import signal
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import FrameType

from sqlalchemy.exc import DBAPIError

from finn_book import __version__
from finn_book.config import Settings, previous_data_dir
from finn_book.db.engine import Database, restorable_backups, was_used
from finn_book.db.lock import data_dir_lock
from finn_book.db.migrate import MigrationError, UnreadableError, cli_command
from finn_book.domain.errors import ConflictError, DomainError
from finn_book.market.base import QuoteProvider
from finn_book.services import autobackup, backup, demo


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="finn-book", description="MyBudget: finanças pessoais locais.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="pasta de dados (padrão: FINN_DATA_DIR ou a pasta de dados do sistema, fora do repositório)",
    )
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="inicia o app (padrão)")
    serve.add_argument("--port", type=int)
    serve.add_argument("--quotes", action="store_true", help="habilita o botão de cotações do Yahoo")
    commands.add_parser("demo", help="carrega dados de demonstração em um banco vazio")
    save = commands.add_parser("backup", help="cria um backup")
    save.add_argument("--to", type=Path, help="pasta de destino")
    load = commands.add_parser("restore", help="substitui os dados por um backup")
    load.add_argument("file", type=Path)
    load.add_argument("--yes", action="store_true", help="confirma a substituição")
    fresh = commands.add_parser("new", help="cria um banco vazio quando o anterior sumiu")
    fresh.add_argument("--yes", action="store_true", help="confirma começar do zero")
    return parser


def _provider(settings: Settings, enabled: bool) -> QuoteProvider | None:
    if not enabled:
        return None
    from finn_book.market import yahoo

    if not yahoo.is_available():
        raise SystemExit("O complemento de cotações não está instalado: uv sync --extra quotes")
    return yahoo.YahooProvider(settings.data_dir / "cache")


def _stop(_signal: int, _frame: FrameType | None) -> None:
    raise SystemExit(0)


def serve(settings: Settings, quotes: bool) -> None:
    from waitress import serve as waitress_serve

    from finn_book.web.app import create_app
    from finn_book.web.security import MAX_REQUEST_BYTES

    provider = _provider(settings, quotes)
    signal.signal(signal.SIGTERM, _stop)
    with data_dir_lock(settings.data_dir):
        database = Database.open(settings.db_path)
        app = create_app(settings, database, provider)
        logging.getLogger(__name__).info(
            "MyBudget em http://127.0.0.1:%s (dados em %s)", settings.public_port, settings.data_dir
        )
        with autobackup.running(database, settings.backups_dir):
            waitress_serve(
                app.server,
                host=settings.host,
                port=settings.port,
                threads=8,
                ident=None,
                max_request_body_size=MAX_REQUEST_BYTES,
            )


def _check_previous_location(settings: Settings) -> None:
    """Older versions kept data in the project. It is never copied on its own: it may be out of date."""
    old = previous_data_dir() / "finn_book.db"
    if not old.is_file():
        # Only backups may be left there.
        saved = restorable_backups(old)
        if not saved:
            return
        old = saved[-1]
    if settings.db_path.exists():
        logging.getLogger(__name__).warning(
            "há dados de uma versão anterior em %s que este banco não usa. "
            "Se você ainda não os trouxe, podem ser registros que faltam aqui: confira antes de apagar qualquer coisa",
            old,
        )
    elif not was_used(settings.db_path):
        bring = cli_command(settings.data_dir, "restore", str(old), "--yes")
        raise ConflictError(
            f"Encontrei dados de uma versão anterior em {old}. Nada foi criado.\n"
            f"Para trazê-los (o original fica intacto): {bring}\n"
            f"Para começar do zero: {cli_command(settings.data_dir, 'new', '--yes')}"
        )


def _restore(settings: Settings, content: bytes) -> str:
    if not settings.db_path.exists():
        # Straight to recover, which validates first: opening would create an empty book even if the file is bad.
        backup.recover(settings.db_path, content, settings.backups_dir)
        return "Restaurado."
    try:
        database = Database.open(settings.db_path)
    except (UnreadableError, MigrationError):
        aside = backup.recover(settings.db_path, content, settings.backups_dir)
        return f"Restaurado. Arquivo ilegível guardado em: {aside}" if aside else "Restaurado."
    safety = backup.restore(database, content, settings.backups_dir, max_bytes=None)
    return f"Restaurado. Backup de segurança: {safety}"


def run(args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    if args.data_dir:
        settings = replace(settings, data_dir=args.data_dir.expanduser().resolve())
    elif not os.environ.get("FINN_DATA_DIR") and args.command in (None, "serve", "demo"):
        _check_previous_location(settings)

    if args.command in (None, "serve"):
        if port := getattr(args, "port", None):
            settings = replace(settings, port=port, public_port=port)
        wanted = os.environ.get("FINN_QUOTES", "").lower() in ("1", "true", "yes")
        serve(settings, wanted or getattr(args, "quotes", False))
    elif args.command == "demo":
        with data_dir_lock(settings.data_dir):
            demo.load_demo(Database.open(settings.db_path))
        print(f"Demonstração carregada em {settings.db_path}")
    elif args.command == "backup":
        if not settings.db_path.is_file():
            raise SystemExit(f"Não há banco em {settings.db_path}")
        # No lock: SQLite's backup API is safe while the server runs.
        print(backup.create_backup(Database(settings.db_path), args.to or settings.backups_dir))
    elif args.command == "restore":
        _run_restore(settings, args.file, args.yes)
    elif args.command == "new":
        _run_new(settings, args.yes)


def is_other_book(file: Path, data_dir: Path) -> bool:
    source = file.resolve().parent
    if not (source / ".lock").exists():
        return False
    # samefile, not string comparison: macOS paths ignore case.
    return not (data_dir.exists() and source.samefile(data_dir))


def _run_restore(settings: Settings, file: Path, confirmed: bool) -> None:
    if not confirmed:
        raise SystemExit("Restaurar substitui todos os dados. Repita com --yes para confirmar.")
    if not file.is_file():
        raise SystemExit(f"Arquivo não encontrado: {file}")
    source = file.resolve().parent
    other_book = is_other_book(file, settings.data_dir)
    # Importing from another data folder: its app must be stopped, or what it saves next is left behind.
    source_lock = data_dir_lock(source) if other_book else contextlib.nullcontext()
    with data_dir_lock(settings.data_dir), source_lock:
        print(_restore(settings, backup.read_backup(file, settings.data_dir)))


def _run_new(settings: Settings, confirmed: bool) -> None:
    if not confirmed:
        raise SystemExit("Isto cria um banco vazio. Repita com --yes para confirmar.")
    with data_dir_lock(settings.data_dir):
        aside = backup.start_over(settings.db_path, settings.backups_dir)
    if aside:
        print(f"Arquivo ilegível guardado em: {aside}")
    print(f"Banco vazio criado em {settings.db_path}")


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("alembic").setLevel(logging.WARNING)
    try:
        run(_parser().parse_args(argv))
    except (DomainError, OSError, sqlite3.Error, DBAPIError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
