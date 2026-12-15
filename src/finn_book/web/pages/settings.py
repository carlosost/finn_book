import base64
import binascii
import logging
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update

from finn_book.db.contents import peek
from finn_book.db.migrate import cli_command
from finn_book.domain import dates, money
from finn_book.domain.errors import DomainError, ValidationError
from finn_book.services import autobackup, backup, cash
from finn_book.web import ui
from finn_book.web.context import Context

log = logging.getLogger(__name__)
CONFIRM_WORD = "RESTAURAR"


def layout(ctx: Context) -> html.Div:
    return ui.page(
        "Configurações",
        dcc.Store(id="settings-epoch", data=ctx.db.state().epoch),
        _opening_panel(cash.get_opening(ctx.db)),
        ui.panel(
            html.P("Seus dados ficam só neste arquivo:"),
            html.Code(str(ctx.settings.db_path), className="path"),
            title="Onde estão os dados",
        ),
        ui.panel(
            html.P("O backup é um arquivo SQLite com tudo: lançamentos, categorias, operações e preços."),
            html.Div(
                [
                    dbc.Button("Baixar backup", id="backup-download", color="primary"),
                    dbc.Button("Criar backup local", id="backup-create", color="secondary", outline=True),
                ],
                className="toolbar",
            ),
            dcc.Download(id="backup-file"),
            html.P(_automatic(ctx), className="tile-note"),
            html.Div(id="backup-result"),
            title="Backup",
        ),
        ui.panel(
            html.P("Restaurar substitui todos os dados. Antes disso, um backup de segurança é criado."),
            html.P("Até 50 MB pela tela. Arquivos maiores, com o app parado:", className="tile-note mb-1"),
            html.Code(
                cli_command(ctx.settings.data_dir, "restore", "ARQUIVO.db", "--yes"), className="path d-block mb-3"
            ),
            dcc.Upload(
                id="restore-upload",
                children="Clique ou arraste um backup .db",
                className="upload mb-3",
                multiple=False,
                max_size=backup.MAX_BYTES,
            ),
            html.P(id="restore-file"),
            ui.field(
                f"Digite {CONFIRM_WORD} para confirmar",
                dbc.Input(id="restore-word", autocomplete="off"),
                "restore-word",
            ),
            dbc.Button("Restaurar", id="restore-run", color="danger", disabled=True, className="mt-3"),
            html.Div(id="restore-result", className="mt-3"),
            title="Restaurar",
        ),
    )


def _automatic(ctx: Context) -> str:
    try:
        saved = autobackup.newest(ctx.settings.backups_dir)
        found = peek(saved) if saved else None
        last = f"{found.saved_at:%d/%m/%Y %H:%M}, com {found.summary}" if found else "ainda nenhum"
    except OSError:
        log.exception("cannot read the backups folder")
        last = "não consigo ler a pasta de backups (o botão Baixar backup funciona mesmo assim)"
    return (
        f"Backup automático em até {autobackup.CHECK_EVERY_SECONDS} segundos depois de cada mudança e ao fechar o app. "
        f"Guarda as {autobackup.KEEP_RECENT} cópias mais recentes, a mais completa de cada dia, "
        f"{autobackup.KEEP_DAYS} dias e {autobackup.KEEP_MONTHS} meses. Último ao abrir esta tela: {last}. "
        "Ficam neste disco: baixe um de vez em quando para guardar fora deste computador."
    )


def _seen(value: cash.Opening | None) -> dict[str, Any] | None:
    return {"date": value[0].isoformat(), "cents": value[1]} if value else None


def _from_seen(data: dict[str, Any] | None) -> cash.Opening | None:
    return (dates.parse_date(data["date"]), int(data["cents"])) if data else None


def _opening_panel(current: cash.Opening | None) -> html.Section:
    day, amount = (current[0].isoformat(), current[1]) if current else (dates.today().isoformat(), None)
    text = ""
    if amount is not None:
        text = ("-" if amount < 0 else "") + money.format_decimal_input(abs(amount), 2)
    return ui.panel(
        html.P(
            "Quanto havia em caixa no começo do dia escolhido. Não conta como receita. "
            "O que tem data anterior continua nos relatórios, mas não muda o caixa."
        ),
        # What this page showed, so a change made in another tab is not overwritten.
        dcc.Store(id="opening-seen", data=_seen(current)),
        html.Div(id="opening-error"),
        html.Div(
            [
                ui.field("Saldo (R$)", dbc.Input(id="opening-amount", value=text), "opening-amount"),
                ui.field("No começo do dia", ui.date_input("opening-date", day), "opening-date"),
            ],
            className="form-grid mb-3",
            **{"data-submit": "opening-save"},
        ),
        html.Div(
            [
                dbc.Button("Salvar saldo inicial", id="opening-save", color="primary"),
                dbc.Button("Remover", id="opening-clear", color="danger", outline=True, disabled=current is None),
            ],
            className="toolbar",
        ),
        title="Saldo inicial",
    )


def register(app: Dash, ctx: Context) -> None:
    @app.callback(
        Output("opening-error", "children"),
        Output("opening-seen", "data"),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("opening-save", "n_clicks"),
        State("opening-amount", "value"),
        State("opening-date", "value"),
        State("opening-seen", "data"),
        State("settings-epoch", "data"),
        running=[(Output("opening-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save_opening(
        clicks: int | None, amount: str | None, day: str | None, seen: dict[str, Any] | None, epoch: str | None
    ) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            new = (dates.parse_date(day), money.parse_signed_brl(amount))
            cash.set_opening(ctx.db, epoch or "", *new, seen=_from_seen(seen))
        except DomainError as error:
            return ui.error_alert(error), no_update, no_update, no_update
        return None, _seen(new), ctx.db.state().token, ui.notice("Saldo inicial salvo.")

    @app.callback(
        Output("opening-error", "children", allow_duplicate=True),
        Output("opening-seen", "data", allow_duplicate=True),
        Output("opening-amount", "value"),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("opening-clear", "n_clicks"),
        State("opening-seen", "data"),
        State("settings-epoch", "data"),
        prevent_initial_call=True,
    )
    def clear_opening(clicks: int | None, seen: dict[str, Any] | None, epoch: str | None) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            cash.clear_opening(ctx.db, epoch or "", _from_seen(seen))
        except DomainError as error:
            return ui.error_alert(error), no_update, no_update, no_update, no_update
        return None, None, "", ctx.db.state().token, ui.notice("Saldo inicial removido.")

    @app.callback(Output("opening-clear", "disabled"), Input("opening-seen", "data"))
    def can_clear(seen: dict[str, Any] | None) -> bool:
        return not seen

    @app.callback(
        Output("backup-file", "data"),
        Input("backup-download", "n_clicks"),
        prevent_initial_call=True,
    )
    def download(clicks: int | None) -> Any:
        ui.require_click(clicks)
        return dcc.send_bytes(backup.backup_bytes(ctx.db), "mybudget-backup.db")

    @app.callback(
        Output("backup-result", "children"),
        Input("backup-create", "n_clicks"),
        prevent_initial_call=True,
    )
    def create(clicks: int | None) -> Any:
        ui.require_click(clicks)
        saved = backup.create_backup(ctx.db, ctx.settings.backups_dir)
        return dbc.Alert(f"Backup criado em {saved}", color="success", className="path")

    # In the browser, so the file is not posted again on every keystroke.
    app.clientside_callback(
        f"""function (name, contents, word) {{
            return [contents ? "Arquivo escolhido: " + name : "", !(contents && word === "{CONFIRM_WORD}")];
        }}""",
        Output("restore-file", "children"),
        Output("restore-run", "disabled"),
        Input("restore-upload", "filename"),
        Input("restore-upload", "contents"),
        Input("restore-word", "value"),
    )

    @app.callback(
        Output("restore-result", "children"),
        Output("restore-upload", "contents"),
        Output("restore-word", "value"),
        Output("changed", "data", allow_duplicate=True),
        Output("settings-epoch", "data"),
        Input("restore-run", "n_clicks"),
        State("restore-upload", "contents"),
        State("restore-word", "value"),
        State("settings-epoch", "data"),
        running=[(Output("restore-run", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def restore(clicks: int | None, contents: str | None, word: str | None, epoch: str | None) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            if not contents or word != CONFIRM_WORD:
                raise ValidationError("Escolha o arquivo e confirme.")
            try:
                content = base64.b64decode(contents.partition(",")[2], validate=True)
            except binascii.Error as error:
                raise ValidationError("O envio do arquivo falhou.") from error
            safety = backup.restore(ctx.db, content, ctx.settings.backups_dir, epoch or "")
        except DomainError as error:
            return ui.error_alert(error), no_update, no_update, no_update, no_update
        log.info("database restored; safety backup at %s", safety)
        done = dbc.Alert(f"Dados restaurados. Backup de segurança: {safety}", color="success", className="path")
        state = ctx.db.state()
        return done, None, "", state.token, state.epoch
