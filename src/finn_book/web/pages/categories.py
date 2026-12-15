from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update

from finn_book.domain.errors import DomainError
from finn_book.services import categories
from finn_book.services.common import Ref
from finn_book.web import ui
from finn_book.web.components import confirm
from finn_book.web.components.filters import KIND_LABEL
from finn_book.web.context import Context

COLUMNS: list[dict[str, Any]] = [
    {"field": "name", "headerName": "Nome", "flex": 2, "minWidth": 150},
    {"field": "kind_label", "headerName": "Tipo"},
    {"field": "uses", "headerName": "Lançamentos", "minWidth": 130, **ui.QUANTITY},
]


def layout(ctx: Context) -> html.Div:
    form = html.Div(
        [
            ui.field(
                "Tipo",
                dbc.Select(
                    id="category-kind",
                    options=[{"label": "Despesa", "value": "expense"}, {"label": "Receita", "value": "income"}],
                    value="expense",
                ),
                "category-kind",
            ),
            ui.field("Nome", dbc.Input(id="category-name", maxLength=categories.NAME_LIMIT), "category-name"),
            html.Div(dbc.Button("Adicionar", id="category-add", color="primary"), className="full"),
        ],
        className="form-grid",
        **{"data-submit": "category-add"},
    )
    rename = dbc.Modal(
        [
            dbc.ModalHeader(dbc.ModalTitle("Renomear categoria")),
            dbc.ModalBody(
                [
                    html.Div(id="category-rename-error"),
                    html.Div(
                        ui.field("Nome", dbc.Input(id="category-rename-name"), "category-rename-name"),
                        **{"data-submit": "category-rename-save"},
                    ),
                ]
            ),
            dbc.ModalFooter(dbc.Button("Salvar", id="category-rename-save", color="primary")),
        ],
        id="category-rename-modal",
        is_open=False,
        centered=True,
    )
    return ui.page(
        "Categorias",
        # The epoch seen when the page opened: adding must not land in a database restored since.
        dcc.Store(id="category-epoch", data=ctx.db.state().epoch),
        dcc.Store(id="category-rename-ref"),
        ui.panel(html.Div(id="category-error"), form, title="Nova categoria"),
        ui.panel(
            html.Div(
                [
                    dbc.Button("Renomear", id="category-rename", color="primary", outline=True, disabled=True),
                    dbc.Button("Excluir", id="category-delete", color="danger", outline=True, disabled=True),
                ],
                className="toolbar",
            ),
            ui.grid("category-grid", COLUMNS),
        ),
        rename,
    )


def register(app: Dash, ctx: Context) -> None:
    @app.callback(
        Output("category-grid", "rowData"),
        Output("category-grid", "selectedRows"),
        Input("changed", "data"),
        Input("category-kind", "id"),
    )
    def table(_changed: str, _mounted: str) -> tuple[Any, ...]:
        rows = [
            {
                "key": str(item.id),
                "id": item.id,
                "epoch": item.ref.epoch,
                "version": item.ref.version,
                "name": item.name,
                "kind_label": KIND_LABEL[item.kind],
                "uses": item.uses,
            }
            for item in categories.list_categories(ctx.db)
        ]
        return rows, []

    @app.callback(
        Output("category-rename", "disabled"),
        Output("category-delete", "disabled"),
        Input("category-grid", "selectedRows"),
    )
    def enable(rows: list[dict[str, Any]] | None) -> tuple[bool, bool]:
        return not rows, not rows

    @app.callback(
        Output("category-name", "value"),
        Output("category-error", "children"),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("category-add", "n_clicks"),
        State("category-kind", "value"),
        State("category-name", "value"),
        State("category-epoch", "data"),
        running=[(Output("category-add", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def add(clicks: int | None, kind: str, name: str | None, epoch: str) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            categories.add_category(ctx.db, epoch, categories.Kind(kind), name)
        except DomainError as error:
            return no_update, ui.error_alert(error), no_update, no_update
        return "", None, ctx.db.state().token, ui.notice("Categoria adicionada.")

    @app.callback(
        Output("category-rename-modal", "is_open"),
        Output("category-rename-name", "value"),
        Output("category-rename-ref", "data"),
        Output("category-rename-error", "children"),
        Input("category-rename", "n_clicks"),
        State("category-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def open_rename(clicks: int | None, rows: list[dict[str, Any]] | None) -> tuple[Any, ...]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        return True, row["name"], {key: row[key] for key in ("epoch", "id", "version")}, None

    @app.callback(
        Output("category-rename-modal", "is_open", allow_duplicate=True),
        Output("category-rename-error", "children", allow_duplicate=True),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("category-rename-save", "n_clicks"),
        State("category-rename-name", "value"),
        State("category-rename-ref", "data"),
        running=[(Output("category-rename-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save_rename(clicks: int | None, name: str | None, ref: dict[str, Any] | None) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            categories.rename_category(ctx.db, Ref.from_data(ref), name)
        except DomainError as error:
            return no_update, ui.error_alert(error), no_update, no_update
        return False, None, ctx.db.state().token, ui.notice("Categoria renomeada.")

    @app.callback(
        Output("confirm-request", "data", allow_duplicate=True),
        Input("category-delete", "n_clicks"),
        State("category-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def delete(clicks: int | None, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        return confirm.request("category", f"Excluir a categoria {row['name']}?", row)
