from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update

from finn_book.domain import dates, money
from finn_book.domain.errors import DomainError
from finn_book.services import assets, prices
from finn_book.web import ui
from finn_book.web.components import confirm
from finn_book.web.context import Context

SOURCE = {"manual": "Manual", "yahoo": "Yahoo", "demo": "Demonstração"}
PRICE_COLUMNS: list[dict[str, Any]] = [
    {"field": "date", "headerName": "Data", "minWidth": 120, **ui.DATE},
    {"field": "ticker", "headerName": "Ativo", "filter": True},
    {"field": "close_e6", "headerName": "Fechamento", "minWidth": 140, **ui.PRICE},
    {"field": "source", "headerName": "Origem"},
]
SPLIT_COLUMNS: list[dict[str, Any]] = [
    {"field": "date", "headerName": "Data ex", "minWidth": 120, **ui.DATE},
    {"field": "ticker", "headerName": "Ativo"},
    {"field": "ratio", "headerName": "Antigas : novas", "minWidth": 140},
    {"field": "cash", "headerName": "Frações em dinheiro", "minWidth": 160, **ui.MONEY},
    {"field": "source", "headerName": "Origem"},
]


def _quotes(ctx: Context) -> html.Section:
    if ctx.provider:
        text = (
            f"Busca no {ctx.provider.name}, fonte não oficial e para uso pessoal. "
            "Os tickers da sua carteira são enviados a esse serviço, só quando você clica. "
            "Preços anteriores a subscrições e cisões podem sair diferentes do negociado."
        )
    else:
        text = (
            "A busca de cotações está desligada e nada sai deste computador. "
            "Para ativá-la, inicie com `make serve-quotes`. Os preços manuais sempre funcionam."
        )
    button = dbc.Button("Atualizar cotações", id="quotes-refresh", color="primary", disabled=not ctx.provider)
    return ui.panel(html.P(text), button, html.Div(id="quotes-result", className="mt-3"), title="Cotações")


def _price_form() -> html.Div:
    return html.Div(
        [
            ui.field("Ativo", dbc.Select(id="price-asset", options=[]), "price-asset", "full"),
            ui.field("Data", ui.date_input("price-date", dates.today().isoformat()), "price-date"),
            ui.field("Preço negociado no dia", dbc.Input(id="price-value", inputmode="decimal"), "price-value"),
            html.Div(dbc.Button("Salvar preço", id="price-save", color="primary"), className="full"),
        ],
        className="form-grid",
    )


def _split_form() -> html.Div:
    return html.Div(
        [
            ui.field("Ativo", dbc.Select(id="split-asset", options=[]), "split-asset"),
            ui.field("Data ex", ui.date_input("split-date"), "split-date"),
            ui.field("A cada ... ações antigas", dbc.Input(id="split-old", inputmode="numeric"), "split-old"),
            ui.field("... recebo novas", dbc.Input(id="split-new", inputmode="numeric"), "split-new"),
            ui.field(
                "Dinheiro recebido pelas frações (opcional)",
                dbc.Input(id="split-cash", inputmode="decimal"),
                "split-cash",
                "full",
            ),
            html.Div(dbc.Button("Salvar evento", id="split-save", color="primary"), className="full"),
        ],
        className="form-grid",
    )


def layout(ctx: Context) -> html.Div:
    return html.Div(
        [
            dcc.Store(id="market-epoch", data=ctx.db.state().epoch),
            _quotes(ctx),
            html.Div(
                [
                    ui.panel(html.Div(id="price-error"), _price_form(), title="Preço manual"),
                    ui.panel(html.Div(id="split-error"), _split_form(), title="Desdobramento ou grupamento"),
                ],
                className="charts",
            ),
            ui.panel(
                html.Div(
                    [
                        dbc.Button("Excluir preço", id="price-delete", color="danger", outline=True, disabled=True),
                        html.Label("Filtrar preços por ativo", htmlFor="price-filter", className="visually-hidden"),
                        dbc.Select(
                            id="price-filter",
                            options=[
                                {"label": "Todos os ativos", "value": "all"},
                                *({"label": item.ticker, "value": str(item.id)} for item in assets.list_assets(ctx.db)),
                            ],
                            value="all",
                            className="w-auto",
                        ),
                        html.Span("Os 2.000 mais recentes do filtro", className="tile-note"),
                    ],
                    className="toolbar",
                ),
                ui.grid("price-grid", PRICE_COLUMNS),
                title="Preços",
            ),
            ui.panel(
                html.Div(
                    dbc.Button("Excluir evento", id="split-delete", color="danger", outline=True, disabled=True),
                    className="toolbar",
                ),
                ui.grid("split-grid", SPLIT_COLUMNS),
                title="Eventos",
            ),
        ],
        className="pt-3",
    )


def _asset_id(value: str | None) -> int | None:
    return int(value) if value and str(value).isdecimal() else None


def register(app: Dash, ctx: Context) -> None:
    @app.callback(
        Output("price-asset", "options"),
        Output("split-asset", "options"),
        Output("price-grid", "rowData"),
        Output("price-grid", "selectedRows"),
        Output("split-grid", "rowData"),
        Output("split-grid", "selectedRows"),
        Input("changed", "data"),
        Input("price-filter", "value"),
    )
    def tables(_changed: str, shown: str | None) -> tuple[Any, ...]:
        epoch = ctx.db.state().epoch
        known = assets.list_assets(ctx.db)
        price_rows = [
            {
                "key": f"{item.asset_id}:{item.date}",
                "epoch": epoch,
                "asset_id": item.asset_id,
                "date": item.date.isoformat(),
                "ticker": item.ticker,
                "is_index": item.is_index,
                "close_e6": item.close_e6,
                "source": SOURCE.get(item.source, item.source),
            }
            for item in prices.list_prices(ctx.db, _asset_id(shown))
        ]
        split_rows = [
            {
                "key": f"{item.asset_id}:{item.ex_date}",
                "epoch": epoch,
                "asset_id": item.asset_id,
                "date": item.ex_date.isoformat(),
                "ticker": item.ticker,
                "ratio": f"{item.denominator} : {item.numerator}",
                "numerator": item.numerator,
                "denominator": item.denominator,
                "cash": item.cash_in_lieu_cents,
                "source": SOURCE.get(item.source, item.source),
            }
            for item in prices.list_splits(ctx.db)
        ]
        return (
            [{"label": item.ticker, "value": str(item.id)} for item in known],
            [{"label": item.ticker, "value": str(item.id)} for item in known if not item.is_index],
            price_rows,
            [],
            split_rows,
            [],
        )

    @app.callback(
        Output("price-value", "value"),
        Output("price-error", "children"),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("price-save", "n_clicks"),
        State("market-epoch", "data"),
        State("price-asset", "value"),
        State("price-date", "value"),
        State("price-value", "value"),
        running=[(Output("price-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save_price(
        clicks: int | None, epoch: str, asset: str | None, day: str | None, value: str | None
    ) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            prices.set_price(ctx.db, epoch, _asset_id(asset), dates.parse_date(day), money.parse_price(value))
        except DomainError as error:
            return no_update, ui.error_alert(error), no_update, no_update
        return "", None, ctx.db.state().token, ui.notice("Preço salvo.")

    @app.callback(
        Output("split-error", "children"),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("split-save", "n_clicks"),
        State("market-epoch", "data"),
        State("split-asset", "value"),
        State("split-date", "value"),
        State("split-old", "value"),
        State("split-new", "value"),
        State("split-cash", "value"),
        running=[(Output("split-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save_split(
        clicks: int | None,
        epoch: str,
        asset: str | None,
        day: str | None,
        old: str | None,
        new: str | None,
        cash: str | None,
    ) -> tuple[Any, ...]:
        ui.require_click(clicks)
        try:
            prices.add_split(
                ctx.db,
                epoch,
                _asset_id(asset),
                dates.parse_date(day),
                money.parse_quantity(new),
                money.parse_quantity(old),
                money.parse_optional_brl(cash),
            )
        except DomainError as error:
            return ui.error_alert(error), no_update, no_update
        return None, ctx.db.state().token, ui.notice("Evento salvo.")

    def register_delete(name: str, noun: str) -> None:
        @app.callback(Output(f"{name}-delete", "disabled"), Input(f"{name}-grid", "selectedRows"))
        def enable(rows: list[dict[str, Any]] | None) -> bool:
            return not rows

        @app.callback(
            Output("confirm-request", "data", allow_duplicate=True),
            Input(f"{name}-delete", "n_clicks"),
            State(f"{name}-grid", "selectedRows"),
            prevent_initial_call=True,
        )
        def delete(clicks: int | None, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
            ui.require_click(clicks)
            row = ui.selected(rows)
            day = dates.format_date(dates.parse_date(row["date"]))
            return confirm.request(name, f"Excluir o {noun} de {row['ticker']} em {day}?", row)

    register_delete("price", "preço")
    register_delete("split", "evento")

    @app.callback(
        Output("quotes-result", "children"),
        Output("changed", "data", allow_duplicate=True),
        Input("quotes-refresh", "n_clicks"),
        running=[(Output("quotes-refresh", "children"), "Atualizando...", "Atualizar cotações")],
        prevent_initial_call=True,
    )
    def refresh(clicks: int | None) -> tuple[Any, Any]:
        ui.require_click(clicks)
        if not ctx.provider:
            return ui.error_alert("A busca de cotações está desligada."), no_update
        results = prices.refresh_quotes(ctx.db, ctx.provider)
        if not results:
            return ui.empty("Registre uma operação antes de buscar cotações."), no_update
        lines = [
            html.Li(f"{item.ticker}: {item.error or f'{item.saved} preços gravados'}", key=item.ticker)
            for item in results
        ]
        failed = any(item.error for item in results)
        alert = dbc.Alert(html.Ul(lines, className="mb-0"), color="warning" if failed else "success")
        return alert, ctx.db.state().token
