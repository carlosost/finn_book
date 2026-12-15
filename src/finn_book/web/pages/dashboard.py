from typing import Any

from dash import Dash, Input, Output, html

from finn_book.domain.dates import format_date
from finn_book.domain.errors import DomainError
from finn_book.domain.money import format_brl
from finn_book.services import cash, portfolio, reports
from finn_book.web import charts
from finn_book.web.components import filters
from finn_book.web.context import Context
from finn_book.web.ui import error_alert, graph, page, panel, tile

P = "dash"


def layout(ctx: Context) -> html.Div:
    return page(
        "Painel",
        html.Div(id="dash-position", className="tiles"),
        panel(filters.layout(ctx, P), html.Div(id="dash-error", className="mt-2"), title="Filtrar lançamentos"),
        html.Div(id="dash-selected", className="tiles"),
        html.Div(
            [
                panel(graph("dash-flow", "Receitas e despesas por mês"), title="Fluxo de caixa mensal"),
                panel(graph("dash-accumulated", "Valores acumulados"), title="Acumulado no período"),
                panel(graph("dash-income", "Receitas por categoria"), title="Receitas por categoria"),
                panel(graph("dash-expense", "Despesas por categoria"), title="Despesas por categoria"),
            ],
            className="charts",
        ),
    )


def register(app: Dash, ctx: Context) -> None:
    filters.register(app, ctx, P)

    @app.callback(Output("dash-position", "children"), Input("changed", "data"))
    def position(_changed: str) -> list[Any]:
        money = cash.cash_position(ctx.db)
        invested = portfolio.market_value(ctx.db)
        if money.opening:
            source = f"Desde o saldo inicial de {format_date(money.opening[0])}"
        else:
            source = "Sem saldo inicial: informe em Configurações"
        return [
            tile("Saldo em caixa", format_brl(money.balance), source, _tone(money.balance)),
            tile("A receber", format_brl(money.income_pending), "Receitas pendentes"),
            tile("A pagar", format_brl(money.expense_pending), "Despesas pendentes"),
            tile("Saldo projetado", format_brl(money.projected), "Caixa com os pendentes", _tone(money.projected)),
            tile("Carteira", format_brl(invested), "Último preço conhecido"),
            tile("Caixa + carteira", format_brl(money.balance + round(invested)), "Seu patrimônio neste app"),
        ]

    @app.callback(
        Output("dash-selected", "children"),
        Output("dash-error", "children"),
        Output("dash-flow", "figure"),
        Output("dash-accumulated", "figure"),
        Output("dash-income", "figure"),
        Output("dash-expense", "figure"),
        Input("changed", "data"),
        Input("dark", "value"),
        *filters.inputs(P),
    )
    def selection(_changed: str, dark: bool, *values: Any) -> tuple[Any, ...]:
        dark = bool(dark)
        try:
            report = reports.build_report(ctx.db, filters.parse(*values))
        except DomainError as error:
            blank = charts.message("Corrija o filtro", dark)
            return [], error_alert(error), blank, blank, blank, blank
        chosen = report.selected
        tiles = [
            tile("Receitas no filtro", format_brl(chosen.income), f"{format_brl(chosen.income_pending)} pendente"),
            tile("Despesas no filtro", format_brl(chosen.expense), f"{format_brl(chosen.expense_pending)} pendente"),
            tile("Resultado no filtro", format_brl(chosen.projected), "Incluindo pendentes", _tone(chosen.projected)),
        ]
        return (
            tiles,
            None,
            charts.cash_flow(report.months, dark),
            charts.accumulated(report.accumulated, dark),
            charts.ranked(report.income_by_category, charts.INCOME, dark),
            charts.ranked(report.expense_by_category, charts.EXPENSE, dark),
        )


def _tone(value: int) -> str:
    return "is-bad" if value < 0 else ""
