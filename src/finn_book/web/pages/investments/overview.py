from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, dcc, html

from finn_book.domain import money
from finn_book.domain.dates import format_date
from finn_book.services import portfolio, trades
from finn_book.web import charts, ui
from finn_book.web.context import Context

SAVED = {"persistence": True, "persistence_type": "session"}
COLUMNS: list[dict[str, Any]] = [
    {"field": "ticker", "headerName": "Ativo", "pinned": "left", "width": 100, "minWidth": 90, "flex": 0},
    {"field": "quantity", "headerName": "Qtde.", **ui.QUANTITY},
    {"field": "average", "headerName": "Preço médio", **ui.MONEY},
    {"field": "price", "headerName": "Último preço", **ui.PRICE},
    {"field": "priced_on", "headerName": "Preço de", **ui.DATE},
    {"field": "value", "headerName": "Valor", **ui.MONEY},
    {"field": "unrealized", "headerName": "Não realizado", **ui.MONEY},
    {"field": "realized", "headerName": "Realizado", **ui.MONEY},
    {"field": "change", "headerName": "Cotação no período", **ui.PERCENT},
]


def layout(ctx: Context) -> html.Div:
    periods = dbc.Select(
        id="portfolio-period",
        options=[{"label": text, "value": key} for key, text in portfolio.PERIODS.items()],
        value="all",
        **SAVED,
    )
    mode = dbc.Select(
        id="portfolio-mode",
        options=[
            {"label": "Carteira × IBOV", "value": "portfolio"},
            {"label": "Ativos × IBOV", "value": "assets"},
        ],
        value="portfolio",
        **SAVED,
    )
    held = sorted({item.ticker for item in trades.list_trades(ctx.db)})
    tickers = dcc.Dropdown(id="portfolio-assets", options=held, multi=True, placeholder="Os primeiros ativos", **SAVED)
    return html.Div(
        [
            html.Div(id="portfolio-warning"),
            html.Div(id="portfolio-tiles", className="tiles five"),
            ui.panel(
                html.Div(
                    [
                        ui.field("Período", periods, "portfolio-period"),
                        ui.field("Comparar", mode, "portfolio-mode"),
                        ui.field("Ativos (até 7, além do IBOV)", tickers, "portfolio-assets", "wide"),
                    ],
                    className="filters mb-3",
                ),
                ui.graph("portfolio-chart", "Rentabilidade comparada ao IBOV"),
                html.P(
                    "Retorno ponderado pelo tempo, só de preço (sem proventos e taxas). O IBOV inclui proventos.",
                    className="tile-note mb-0",
                ),
                title="Rentabilidade",
            ),
            ui.panel(ui.grid("portfolio-grid", COLUMNS, selectable=False), title="Posições"),
            ui.panel(
                dbc.Switch(id="portfolio-held", label="Comparar só com os ativos da carteira", value=False, **SAVED),
                ui.graph("portfolio-sectors", "Setores da carteira comparados ao IBOV"),
                html.P(
                    "Carteira por valor de mercado. IBOV pela composição de referência da planilha original "
                    "(cerca de 2023, não se atualiza).",
                    className="tile-note mb-0",
                ),
                title="Setores",
            ),
        ],
        className="pt-3",
    )


def _tiles(data: portfolio.Portfolio) -> list[Any]:
    change = data.returns[-1][1] if data.returns else None
    index = data.benchmark[-1][1] if data.benchmark else None
    versus = f"IBOV {money.format_percent(index)}" if index is not None else "IBOV sem cotações"
    return [
        ui.tile("Valor atual", money.format_brl(data.value)),
        ui.tile("Custo das posições", money.format_brl(data.cost)),
        ui.tile("Não realizado", money.format_brl(data.unrealized), tone=_tone(float(data.unrealized))),
        ui.tile("Realizado", money.format_brl(data.realized), tone=_tone(float(data.realized))),
        ui.tile(
            "Retorno no período",
            "sem dados" if change is None else money.format_percent(change),
            versus,
            _tone(change or 0),
        ),
    ]


def _tone(value: float) -> str:
    if value > 0:
        return "is-good"
    return "is-bad" if value < 0 else ""


def _warning(data: portfolio.Portfolio) -> Any:
    if not data.positions:
        return ui.empty("Nenhuma operação ainda. Registre a primeira em Operações.")
    parts = []
    if data.has_demo_prices:
        parts.append("Há cotações de demonstração: são fictícias, não são preços de mercado.")
    if data.as_of:
        parts.append(f"Dados até {format_date(data.as_of)}.")
    return dbc.Alert(" ".join(parts), color="secondary", className="py-2")


def _rows(data: portfolio.Portfolio) -> list[dict[str, Any]]:
    return [
        {
            "key": item.ticker,
            "ticker": item.ticker,
            "is_index": False,
            "quantity": item.quantity,
            "average": round(item.average),
            "price": round(item.price_e6),
            "priced_on": item.priced_on.isoformat() if item.priced_on else None,
            "value": round(item.value),
            "unrealized": round(item.unrealized),
            "realized": round(item.realized),
            "change": item.change,
        }
        for item in data.positions
    ]


def chart_series(data: portfolio.Portfolio, mode: str | None, wanted: list[str] | None) -> list[tuple[str, int, Any]]:
    if mode != "assets":
        return [("Carteira", 0, data.returns), ("IBOV", 1, data.benchmark)]
    names = list(data.asset_returns)
    # The slot comes from the full list, so filtering never repaints the other lines. 1 is the index's.
    slots = {name: 0 if i == 0 else i + 1 for i, name in enumerate(names)}
    shown = [name for name in names if not wanted or name in wanted][: charts.MAX_SERIES - 1]
    return [("IBOV", 1, data.benchmark), *((name, slots[name], data.asset_returns[name]) for name in shown)]


def register(app: Dash, ctx: Context) -> None:
    @app.callback(
        Output("portfolio-warning", "children"),
        Output("portfolio-tiles", "children"),
        Output("portfolio-grid", "rowData"),
        Output("portfolio-assets", "options"),
        Output("portfolio-chart", "figure"),
        Output("portfolio-sectors", "figure"),
        Output("portfolio-sectors", "style"),
        Input("changed", "data"),
        Input("dark", "value"),
        Input("portfolio-period", "value"),
        Input("portfolio-mode", "value"),
        Input("portfolio-assets", "value"),
        Input("portfolio-held", "value"),
    )
    def render(
        _changed: str, dark: bool, period: str, mode: str, wanted: list[str] | None, held: bool
    ) -> tuple[Any, ...]:
        data = portfolio.build_portfolio(ctx.db, period)
        sectors = (data.sectors_held if held else data.sectors) if data.open_positions else []
        return (
            _warning(data),
            _tiles(data),
            _rows(data),
            list(data.asset_returns),
            charts.returns(chart_series(data, mode, wanted), bool(dark)),
            charts.sectors(sectors, bool(dark)),
            {"height": f"{max(240, 70 + 38 * len(sectors))}px"},
        )
