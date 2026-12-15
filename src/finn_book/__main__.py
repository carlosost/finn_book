"""Command line: serve, demo, backup, restore."""

import argparse
import logging
import signal
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import FrameType

from finn_book import __version__
from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.db.lock import data_dir_lock
from finn_book.db.migrate import SchemaError
from finn_book.domain.errors import DomainError
from finn_book.market.base import QuoteProvider
from finn_book.services import backup, demo


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="finn-book", description="MyBudget: finanças pessoais locais.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--data-dir", type=Path, help="pasta de dados (padrão: FINN_DATA_DIR ou ./data do projeto)")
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
        app = create_app(settings, Database.open(settings.db_path), provider)
        logging.getLogger(__name__).info(
            "MyBudget em http://127.0.0.1:%s (dados em %s)", settings.public_port, settings.data_dir
        )
        waitress_serve(
            app.server,
            host=settings.host,
            port=settings.port,
            threads=8,
            ident=None,
            max_request_body_size=MAX_REQUEST_BYTES,
        )


def run(args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    if args.data_dir:
        settings = replace(settings, data_dir=args.data_dir.expanduser().resolve())

    if args.command in (None, "serve"):
        if port := getattr(args, "port", None):
            settings = replace(settings, port=port, public_port=port)
        serve(settings, getattr(args, "quotes", False))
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
        if not args.yes:
            raise SystemExit("Restaurar substitui todos os dados. Repita com --yes para confirmar.")
        if not args.file.is_file():
            raise SystemExit(f"Arquivo não encontrado: {args.file}")
        with data_dir_lock(settings.data_dir):
            content, path = args.file.read_bytes(), settings.db_path
            try:
                database = Database.open(path)
            except SchemaError:
                safety = backup.recover(path, content, settings.backups_dir)
            else:
                safety = backup.restore(database, content, settings.backups_dir, max_bytes=None)
        print(f"Restaurado. Backup de segurança: {safety}")


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("alembic").setLevel(logging.WARNING)
    try:
        run(_parser().parse_args(argv))
    except DomainError as error:
        print(f"Erro: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
