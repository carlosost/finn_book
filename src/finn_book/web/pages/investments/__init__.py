"""Investments: overview, trades, and market data."""

import json

from dash import Dash, Input, Output, html

from finn_book.web import ui
from finn_book.web.context import Context
from finn_book.web.pages.investments import market, overview, trading

# Own tabs: dbc.Tabs gives every tab the same id and an aria-controls that points nowhere.
TABS = (
    ("overview", "Visão geral", overview),
    ("trading", "Operações", trading),
    ("market", "Preços e eventos", market),
)
_HIDDEN = {"display": "none"}


def layout(ctx: Context) -> html.Div:
    first = TABS[0][0]
    buttons = [
        html.Li(
            html.Button(
                label,
                id=f"tab-{key}",
                type="button",
                role="tab",
                className="nav-link active" if key == first else "nav-link",
                **{"aria-controls": f"panel-{key}", "aria-selected": "true" if key == first else "false"},
            ),
            className="nav-item",
            role="presentation",
        )
        for key, label, _ in TABS
    ]
    panels = [
        html.Div(
            module.layout(ctx),
            id=f"panel-{key}",
            role="tabpanel",
            style={} if key == first else _HIDDEN,
            **{"aria-labelledby": f"tab-{key}"},
        )
        for key, _, module in TABS
    ]
    return ui.page("Investimentos", html.Ul(buttons, className="nav nav-tabs mb-3", role="tablist"), *panels)


def register(app: Dash, ctx: Context) -> None:
    keys = [key for key, _, _ in TABS]
    app.clientside_callback(
        """function (...clicks) {
            const keep = window.dash_clientside.no_update;
            const from = window.dash_clientside.callback_context.triggered_id;
            if (!from || !clicks.some(Boolean)) return Array(clicks.length * 3).fill(keep);
            const keys = __KEYS__;
            // Grids and charts drawn while hidden need to measure again.
            setTimeout(() => window.dispatchEvent(new Event("resize")), 50);
            return [
                ...keys.map((key) => (from === "tab-" + key ? "nav-link active" : "nav-link")),
                ...keys.map((key) => (from === "tab-" + key ? "true" : "false")),
                ...keys.map((key) => (from === "tab-" + key ? {} : { display: "none" })),
            ];
        }""".replace("__KEYS__", json.dumps(keys)),
        *[Output(f"tab-{key}", "className") for key in keys],
        *[Output(f"tab-{key}", "aria-selected") for key in keys],
        *[Output(f"panel-{key}", "style") for key in keys],
        *[Input(f"tab-{key}", "n_clicks") for key in keys],
        prevent_initial_call=True,
    )
    overview.register(app, ctx)
    trading.register(app, ctx)
    market.register(app, ctx)
