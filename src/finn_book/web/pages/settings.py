import base64
import binascii
import logging
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update

from finn_book.domain.errors import DomainError, ValidationError
from finn_book.services import backup
from finn_book.web import ui
from finn_book.web.context import Context

log = logging.getLogger(__name__)
CONFIRM_WORD = "RESTAURAR"


def layout(ctx: Context) -> html.Div:
    return ui.page(
        "Configurações",
        dcc.Store(id="settings-epoch", data=ctx.db.state().epoch),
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
            html.Div(id="backup-result"),
            title="Backup",
        ),
        ui.panel(
            html.P("Restaurar substitui todos os dados. Antes disso, um backup de segurança é criado."),
            html.P("Até 50 MB pela tela. Arquivos maiores: make restore FILE=arquivo.db", className="tile-note"),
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


def register(app: Dash, ctx: Context) -> None:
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
