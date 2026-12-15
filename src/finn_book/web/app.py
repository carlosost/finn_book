"""Application factory. Importing this module has no side effects."""

import logging
from pathlib import Path
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, set_props
from dash.exceptions import PreventUpdate

from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.market.base import QuoteProvider
from finn_book.web import security, ui
from finn_book.web.components import confirm, entry_form
from finn_book.web.context import BackupHealth, Context
from finn_book.web.pages import categories, dashboard, entries, investments
from finn_book.web.pages import settings as settings_page

log = logging.getLogger(__name__)
POLL_MS = 5000

PAGES: dict[str, tuple[str, Any]] = {
    "/": ("Painel", dashboard),
    "/lancamentos": ("Lançamentos", entries),
    "/categorias": ("Categorias", categories),
    "/investimentos": ("Investimentos", investments),
    "/configuracoes": ("Configurações", settings_page),
}
OLD_PATHS = {"/dashboards": "/", "/extratos": "/lancamentos"}

INDEX = """<!DOCTYPE html>
<html lang="pt-BR">
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>
"""


def render_page(ctx: Context, path: str | None) -> Any:
    path = (path or "/").rstrip("/") or "/"
    path = OLD_PATHS.get(path, path)
    if path not in PAGES:
        return ui.page("Página não encontrada", dcc.Link("Voltar ao painel", href="/"))
    return PAGES[path][1].layout(ctx)


def _token(ctx: Context) -> str:
    try:
        return ctx.db.token_soon() or ""
    except Exception:
        # The page still has to load: it carries the warning that says what to do.
        log.exception("cannot read the database")
        return ""


def shell(ctx: Context) -> html.Div:
    """Rebuilt on every page load, so a reload always shows what is in the database."""
    sidebar = html.Aside(
        [
            html.P("MyBudget", className="brand"),
            html.Div(
                [
                    dbc.Button("+ Receita", id="new-income", color="success"),
                    dbc.Button("+ Despesa", id="new-expense", color="danger"),
                ],
                className="quick-actions",
            ),
            dbc.Nav(
                [dbc.NavLink(label, href=path, active="exact") for path, (label, _) in PAGES.items()],
                vertical=True,
                pills=True,
            ),
            html.Div(
                dbc.Switch(id="dark", label="Tema escuro", value=False, persistence=True, persistence_type="local"),
                className="theme-toggle",
            ),
        ],
        className="sidebar",
    )
    return html.Div(
        [
            dcc.Location(id="url"),
            dcc.Store(id="changed", data=_token(ctx)),
            dcc.Store(id="theme-applied"),
            dcc.Interval(id="poll", interval=POLL_MS),
            html.Div(
                [
                    sidebar,
                    html.Main(
                        [html.Div(id="backup-alert", className="backup-alert", role="status"), html.Div(id="page")],
                        className="main",
                    ),
                ],
                className="shell",
            ),
            html.Div(id="notices", className="notices", **{"aria-live": "polite"}),
            entry_form.layout(),
            confirm.layout(),
        ]
    )


def _on_error(error: Exception) -> None:
    log.exception("callback failed", exc_info=error)
    message = "Ocorreu um erro inesperado. Confira o log e recarregue a página antes de repetir."
    set_props("notices", {"children": ui.notice(message, "danger")})


def create_app(
    settings: Settings,
    db: Database,
    provider: QuoteProvider | None = None,
    backups: BackupHealth | None = None,
) -> Dash:
    ctx = Context(settings, db, provider, backups)
    app = Dash(
        __name__,
        assets_folder=str(Path(__file__).parent / "assets"),
        assets_ignore=r".*\.txt",
        index_string=INDEX,
        title="MyBudget",
        update_title=None,
        serve_locally=True,
        suppress_callback_exceptions=True,
        meta_tags=[{"name": "viewport", "content": "width=device-width, initial-scale=1"}],
        on_error=_on_error,
        # Dash 4.5 server features this app does not use; explicit so the environment cannot turn them on.
        enable_mcp=False,
        websocket_callbacks=False,
        shared_storage=None,
        health_endpoint="healthz",
    )

    def layout() -> html.Div:
        return shell(ctx)

    app.layout = layout

    entry_form.register(app, ctx)
    confirm.register(app, ctx)
    for _, module in PAGES.values():
        module.register(app, ctx)

    @app.callback(Output("page", "children"), Input("url", "pathname"))
    def route(path: str | None) -> Any:
        return render_page(ctx, path)

    @app.callback(
        Output("changed", "data", allow_duplicate=True),
        Input("poll", "n_intervals"),
        State("changed", "data"),
        prevent_initial_call=True,
    )
    def poll(_tick: int, known: str | None) -> str:
        token = _token(ctx)
        if not token or token == known:
            raise PreventUpdate
        return token

    @app.callback(Output("backup-alert", "children"), Input("poll", "n_intervals"), Input("changed", "data"))
    def backup_alert(_tick: int | None, _changed: str | None) -> Any:
        problem = ctx.backups.problem() if ctx.backups else None
        return dbc.Alert(problem, color="danger") if problem else None

    app.clientside_callback(
        """function (dark) {
            document.documentElement.setAttribute("data-bs-theme", dark ? "dark" : "light");
            document.body.setAttribute("data-ag-theme-mode", dark ? "dark" : "light");
            return Boolean(dark);
        }""",
        Output("theme-applied", "data"),
        Input("dark", "value"),
    )

    security.install(app.server, settings, app.csp_hashes())
    return app
