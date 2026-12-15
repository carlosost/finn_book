"""The filter row used by the dashboard and the statements."""

from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html

from finn_book.domain import dates
from finn_book.services import categories, entries
from finn_book.web.context import Context
from finn_book.web.ui import date_input, field

PERIODS = {
    "all": "Todo o histórico",
    "month": "Este mês",
    "year": "Este ano",
    "last12": "Últimos 12 meses",
    "custom": "Personalizado",
}
SAVED: dict[str, Any] = {"persistence": True, "persistence_type": "session"}
KIND_LABEL = {categories.Kind.INCOME: "Receita", categories.Kind.EXPENSE: "Despesa"}


def category_options(ctx: Context) -> list[dict[str, Any]]:
    return [
        {"label": f"{item.name} ({KIND_LABEL[item.kind].lower()})", "value": item.id}
        for item in categories.list_categories(ctx.db)
    ]


def layout(ctx: Context, prefix: str) -> html.Div:
    def select(name: str, label: str, options: dict[str, str]) -> html.Div:
        component_id = f"{prefix}-{name}"
        choices = [{"label": text, "value": value} for value, text in options.items()]
        control = dbc.Select(id=component_id, options=choices, value=next(iter(options)), **SAVED)
        return field(label, control, component_id)

    return html.Div(
        [
            select("period", "Período", PERIODS),
            html.Div(
                [
                    field("De", date_input(f"{prefix}-start", **SAVED), f"{prefix}-start"),
                    field("Até", date_input(f"{prefix}-end", **SAVED), f"{prefix}-end"),
                ],
                id=f"{prefix}-custom",
                style={"display": "none"},
            ),
            select("status", "Situação", {"any": "Todas", "paid": "Pago / recebido", "pending": "Pendente"}),
            select("fixed", "Fixo", {"any": "Todos", "yes": "Somente fixos", "no": "Somente variáveis"}),
            field(
                "Categorias",
                dcc.Dropdown(
                    id=f"{prefix}-categories",
                    options=category_options(ctx),
                    multi=True,
                    placeholder="Todas",
                    labels={
                        "select_all": "Selecionar todas",
                        "deselect_all": "Limpar seleção",
                        "selected_count": "{num_selected} selecionadas",
                        "search": "Buscar",
                        "clear_search": "Limpar busca",
                        "clear_selection": "Limpar seleção",
                        "no_options_found": "Nenhuma categoria",
                    },
                    **SAVED,
                ),
                f"{prefix}-categories",
                "wide",
            ),
        ],
        className="filters",
    )


def inputs(prefix: str) -> list[Input]:
    names = ("period", "start", "end", "status", "fixed", "categories")
    return [Input(f"{prefix}-{name}", "value") for name in names]


def parse(
    period: str | None,
    start: str | None,
    end: str | None,
    status: str | None,
    fixed: str | None,
    chosen: list[int] | None,
    kind: str | None = None,
) -> entries.EntryFilter:
    return entries.EntryFilter(
        period=dates.period_for(period, dates.today(), start, end),
        kind=categories.Kind(kind) if kind in ("income", "expense") else None,
        category_ids=tuple(int(item) for item in chosen or ()),
        settled={"paid": True, "pending": False}.get(status or ""),
        fixed={"yes": True, "no": False}.get(fixed or ""),
    )


def register(app: Dash, ctx: Context, prefix: str) -> None:
    @app.callback(Output(f"{prefix}-custom", "style"), Input(f"{prefix}-period", "value"))
    def show_custom(period: str | None) -> dict[str, str]:
        return {"display": "block" if period == "custom" else "none"}

    @app.callback(
        Output(f"{prefix}-categories", "options"),
        Input("changed", "data"),
        State(f"{prefix}-period", "value"),
        prevent_initial_call=True,
    )
    def refresh_options(_changed: str, _mounted: str) -> list[dict[str, Any]]:
        # Only the options: the user's selection must survive a save.
        return category_options(ctx)
