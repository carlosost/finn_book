"""Command line: serve, demo, backup, restore."""

import argparse
import contextlib
import logging
import os
import signal
import sqlite3
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import FrameType

from sqlalchemy.exc import DBAPIError

from finn_book import __version__, hangup
from finn_book.config import Settings, previous_data_dir
from finn_book.db.contents import peek
from finn_book.db.engine import BackupChoice, Database, backup_options, read_contents, was_used
from finn_book.db.lock import data_dir_lock
from finn_book.db.migrate import MigrationError, UnreadableError, cli_command
from finn_book.domain.errors import ConflictError, DomainError
from finn_book.market.base import QuoteProvider
from finn_book.services import autobackup, backup, demo

# `make stop` looks for this in the log.
NOT_SAVED = "PAROU SEM BACKUP"
_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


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


_stopping = False


def _stop(_signal: int, _frame: FrameType | None) -> None:
    # Only a flag. An exception raised from a handler can land in a GC callback, where Python swallows it.
    global _stopping
    _stopping = True


def stop_requested() -> bool:
    return _stopping


def _reset_stop() -> None:
    global _stopping
    _stopping = False


def _let_go_of_dead_output() -> None:
    """What is left in the buffer of a closed terminal would turn the exit status into 120."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:  # started with that descriptor closed
            continue
        try:
            stream.flush()
        except OSError:
            with open(os.devnull, "w") as nowhere:
                os.dup2(nowhere.fileno(), stream.fileno())


def serve(settings: Settings, quotes: bool) -> None:
    from waitress import create_server

    from finn_book.web.app import create_app
    from finn_book.web.security import MAX_REQUEST_BYTES

    provider = _provider(settings, quotes)
    _reset_stop()
    if hangup.make_ignores_hangup():
        signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as in `nohup make serve`
    heeds_hangup = signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN
    for number in _STOP_SIGNALS:
        # nohup and background jobs ignore HUP or INT on purpose.
        if number == signal.SIGTERM or signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, _stop)
    with data_dir_lock(settings.data_dir):
        database = Database.open(settings.db_path)
        automatic = autobackup.AutoBackup(database, settings.backups_dir)
        app = create_app(settings, database, provider, backups=automatic)
        server = create_server(
            app.server,
            host=settings.host,
            port=settings.port,
            threads=8,
            ident=None,
            max_request_body_size=MAX_REQUEST_BYTES,
        )
        serving = threading.Thread(target=server.run, name="http", daemon=True)
        with automatic.running():
            serving.start()
            logging.getLogger(__name__).info(
                "MyBudget em http://127.0.0.1:%s (dados em %s)", settings.public_port, settings.data_dir
            )
            hung_up = False
            while not (hung_up or stop_requested()) and serving.is_alive():
                time.sleep(0.2)
                hung_up = heeds_hangup and hangup.make_was_hung_up()
            crashed = not (hung_up or stop_requested())
            # Lets writes in flight finish and takes no more, so the last backup really is the last state.
            server.task_dispatcher.shutdown()
    if not automatic.saved_on_stop:
        # A closed terminal cannot be written to; the exit status still says it.
        with contextlib.suppress(OSError):
            print(
                f"{NOT_SAVED}: as últimas mudanças ficaram só no banco em {settings.db_path}. "
                "Veja o erro acima e rode o comando backup.",
                file=sys.stderr,
                flush=True,
            )
    _let_go_of_dead_output()
    if not automatic.saved_on_stop:
        raise SystemExit(3)
    if crashed:
        raise SystemExit("O servidor parou sozinho. O backup final foi feito.")


def _check_previous_location(settings: Settings) -> None:
    """Older versions kept data in the project. It is never copied on its own: it may be out of date."""
    old = previous_data_dir() / "finn_book.db"
    in_use = settings.db_path.exists()
    if not in_use and was_used(settings.db_path):
        return  # opening will refuse, and offer this folder's own backups
    if old.is_file() and in_use:
        logging.getLogger(__name__).warning(
            "há dados de uma versão anterior em %s que este banco não usa. "
            "Se você ainda não os trouxe, podem ser registros que faltam aqui: confira antes de apagar qualquer coisa",
            old,
        )
        return
    choice = backup_options(old)
    if in_use:
        if choice.suggested:
            logging.getLogger(__name__).warning(
                "há backups de uma versão anterior em %s que este banco não usa", choice.suggested.parent
            )
        return

    try:
        book = read_contents(old) if old.is_file() else None
    except ConflictError:
        book = peek(old)  # could not be checked; restore will check it
    # An emptied book must not be offered over a backup of it that still has the records.
    prefer_book = old.is_file() and (choice.suggested is None or (book is not None and book.records > 0))
    source = old if prefer_book else choice.suggested
    if source or was_used(old):
        raise ConflictError("\n".join(_previous_offer(settings, old, source, choice)))


def _previous_offer(settings: Settings, old: Path, source: Path | None, choice: BackupChoice) -> list[str]:
    def bring(file: Path) -> str:
        return cli_command(settings.data_dir, "restore", str(file), "--yes")

    lines = [f"Encontrei dados de uma versão anterior em {source or old.parent / 'backups'}. Nada foi criado."]
    if source:
        held = peek(source)
        lines.append(f"Contém: {held.summary if held else 'não foi possível ler'}")
        fuller = choice.fullest or choice.suggested
        more = peek(fuller) if fuller and fuller != source else None
        if fuller and more and more.records > (held.records if held else -1):
            lines.append("ATENÇÃO: há um backup com mais registros. Confira antes de trazer.")
            lines.append(f"Ou, para trazer o de mais registros: {bring(fuller)}")
        lines.append(f"Para trazê-los (o original fica intacto): {bring(source)}")
    else:
        lines.append("Nenhum backup de lá passou na verificação: confira a pasta antes de começar do zero.")
    lines.append(f"Para começar do zero: {cli_command(settings.data_dir, 'new', '--yes')}")
    # The listing's mark is for that folder's own recovery, which is not what is offered here.
    lines.extend(line.replace("  > ", "    ").replace(" (> é o sugerido)", "") for line in choice.listing)
    return lines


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
            _protect(settings)
        print(f"Demonstração carregada em {settings.db_path}")
    elif args.command == "backup":
        if not settings.db_path.is_file():
            raise SystemExit(f"Não há banco em {settings.db_path}")
        # No lock: SQLite's backup API is safe while the server runs.
        print(_backup(settings, args.to))
    elif args.command == "restore":
        _run_restore(settings, args.file, args.yes)
    elif args.command == "new":
        _run_new(settings, args.yes)


def _protect(settings: Settings) -> None:
    """A change made from the terminal is backed up at once: no server is running to do it."""
    if not autobackup.AutoBackup(Database(settings.db_path), settings.backups_dir).tick():
        print("ATENÇÃO: o backup automático falhou. Veja o erro acima e rode o comando backup.", file=sys.stderr)


def is_other_book(file: Path, data_dir: Path) -> bool:
    source = file.resolve().parent
    if not (source / ".lock").exists():
        return False
    # samefile, not string comparison: macOS paths ignore case.
    return not (data_dir.exists() and source.samefile(data_dir))


def _backup(settings: Settings, to: Path | None) -> Path:
    made = backup.create_backup(Database(settings.db_path), to or settings.backups_dir)
    if to and to.resolve() != settings.backups_dir.resolve():
        with contextlib.closing(sqlite3.connect(made)) as connection:
            connection.execute("PRAGMA user_version = 0")  # a number from another folder would mislead recovery
    return made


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
        if found := peek(settings.db_path):
            print(f"Agora o banco tem: {found.summary}")
        _protect(settings)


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
