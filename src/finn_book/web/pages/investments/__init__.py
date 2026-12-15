"""Investments: overview, trades, and market data."""

import dash_bootstrap_components as dbc
from dash import Dash, html

from finn_book.web import ui
from finn_book.web.context import Context
from finn_book.web.pages.investments import market, overview, trading


def layout(ctx: Context) -> html.Div:
    return ui.page(
        "Investimentos",
        dbc.Tabs(
            [
                dbc.Tab(overview.layout(ctx), label="Visão geral", tab_id="overview"),
                dbc.Tab(trading.layout(ctx), label="Operações", tab_id="trading"),
                dbc.Tab(market.layout(ctx), label="Preços e eventos", tab_id="market"),
            ],
            id="investments-tabs",
            active_tab="overview",
            className="mb-3",
        ),
    )


def register(app: Dash, ctx: Context) -> None:
    overview.register(app, ctx)
    trading.register(app, ctx)
    market.register(app, ctx)
