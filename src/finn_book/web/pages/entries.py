from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, html

from finn_book.domain import dates, money
from finn_book.domain.errors import DomainError
from finn_book.services import entries
from finn_book.services.categories import Kind
from finn_book.services.common import Ref
from finn_book.web import ui
from finn_book.web.components import confirm, entry_form, filters
from finn_book.web.context import Context

P = "entries"
COLUMNS: list[dict[str, Any]] = [
    {"field": "date", "headerName": "Data", "minWidth": 120, **ui.DATE},
    {"field": "amount_cents", "headerName": "Valor", "minWidth": 140, **ui.MONEY},
    {"field": "kind_label", "headerName": "Tipo"},
    {"field": "category", "headerName": "Categoria", "minWidth": 140, "filter": True},
    {"field": "description", "headerName": "Descrição", "minWidth": 170, "flex": 2, "filter": True},
    {"field": "status", "headerName": "Situação", "minWidth": 120},
    {"field": "fixed_label", "headerName": "Fixo", "minWidth": 90},
]


def _status(item: entries.EntryView) -> str:
    if not item.settled:
        return "Pendente"
    return "Recebido" if item.kind is Kind.INCOME else "Pago"


def to_row(item: entries.EntryView) -> dict[str, Any]:
    return {
        "key": str(item.ref.id),
        "id": item.ref.id,
        "epoch": item.ref.epoch,
        "version": item.ref.version,
        "kind": item.kind.value,
        "kind_label": filters.KIND_LABEL[item.kind],
        "date": item.date.isoformat(),
        "category_id": item.category_id,
        "category": item.category,
        "description": item.description,
        "amount_cents": item.amount_cents,
        "settled": item.settled,
        "status": _status(item),
        "fixed": item.fixed,
        "fixed_label": "Sim" if item.fixed else "Não",
    }


def layout(ctx: Context) -> html.Div:
    kinds = dbc.RadioItems(
        id="entries-kind",
        options=[
            {"label": "Todos", "value": "all"},
            {"label": "Receitas", "value": "income"},
            {"label": "Despesas", "value": "expense"},
        ],
        value="all",
        inline=True,
        **filters.SAVED,
    )
    return ui.page(
        "Lançamentos",
        ui.panel(kinds, html.Div(className="mb-3"), filters.layout(ctx, P), html.Div(id="entries-error")),
        html.Div(id="entries-totals", className="tiles"),
        ui.panel(
            html.Div(
                [
                    dbc.Button("Editar", id="entries-edit", color="primary", outline=True, disabled=True),
                    dbc.Button(
                        "Alternar pago / pendente", id="entries-toggle", color="secondary", outline=True, disabled=True
                    ),
                    dbc.Button("Excluir", id="entries-delete", color="danger", outline=True, disabled=True),
                ],
                className="toolbar",
            ),
            ui.grid("entries-grid", COLUMNS),
        ),
    )


def register(app: Dash, ctx: Context) -> None:
    filters.register(app, ctx, P)

    @app.callback(
        Output("entries-grid", "rowData"),
        Output("entries-grid", "selectedRows"),
        Output("entries-totals", "children"),
        Output("entries-error", "children"),
        Input("changed", "data"),
        *filters.inputs(P),
        Input("entries-kind", "value"),
    )
    def statement(_changed: str, *values: Any) -> tuple[Any, ...]:
        try:
            found = entries.list_entries(ctx.db, filters.parse(*values))
        except DomainError as error:
            return [], [], [], ui.error_alert(error)
        income = sum(item.amount_cents for item in found if item.kind is Kind.INCOME)
        expense = sum(item.amount_cents for item in found if item.kind is Kind.EXPENSE)
        tiles = [
            ui.tile("Receitas", money.format_brl(income)),
            ui.tile("Despesas", money.format_brl(expense)),
            ui.tile("Resultado", money.format_brl(income - expense), f"{len(found)} lançamento(s)"),
        ]
        return [to_row(item) for item in found], [], tiles, None

    @app.callback(
        Output("entries-edit", "disabled"),
        Output("entries-toggle", "disabled"),
        Output("entries-delete", "disabled"),
        Input("entries-grid", "selectedRows"),
    )
    def enable(rows: list[dict[str, Any]] | None) -> tuple[bool, bool, bool]:
        return (not rows,) * 3

    @app.callback(
        Output("entry-open", "data", allow_duplicate=True),
        Input("entries-edit", "n_clicks"),
        State("entries-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def edit(clicks: int | None, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        return entry_form.open_request(Kind(row["kind"]), row)

    @app.callback(
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("entries-toggle", "n_clicks"),
        State("entries-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def toggle(clicks: int | None, rows: list[dict[str, Any]] | None) -> tuple[Any, Any]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        try:
            entries.set_settled(ctx.db, Ref.from_data(row), not row["settled"])
        except DomainError as error:
            return ctx.db.state().token, ui.notice(str(error), "danger")
        return ctx.db.state().token, ui.notice("Situação atualizada.")

    @app.callback(
        Output("confirm-request", "data", allow_duplicate=True),
        Input("entries-delete", "n_clicks"),
        State("entries-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def delete(clicks: int | None, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        day = dates.format_date(dates.parse_date(row["date"]))
        amount = money.format_brl(int(row["amount_cents"]))
        return confirm.request("entry", f"Excluir {amount} em {row['category']}, de {day}?", row)
