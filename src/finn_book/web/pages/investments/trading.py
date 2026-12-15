import uuid
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update
from dash import ctx as callback
from dash.exceptions import PreventUpdate

from finn_book.domain import dates, money
from finn_book.domain.errors import DomainError
from finn_book.domain.positions import Side
from finn_book.services import cash, trades
from finn_book.services.common import Ref
from finn_book.web import ui
from finn_book.web.components import confirm
from finn_book.web.context import Context

SIDE_LABEL = {Side.BUY: "Compra", Side.SELL: "Venda"}
COLUMNS: list[dict[str, Any]] = [
    {"field": "date", "headerName": "Data", "minWidth": 120, **ui.DATE},
    {"field": "side_label", "headerName": "Tipo"},
    {"field": "ticker", "headerName": "Ativo", "filter": True},
    {"field": "quantity", "headerName": "Quantidade", "minWidth": 130, **ui.QUANTITY},
    {"field": "price_e6", "headerName": "Preço", "minWidth": 120, **ui.PRICE},
    {"field": "value", "headerName": "Total", "minWidth": 130, **ui.MONEY},
    {"field": "cash_label", "headerName": "Caixa", "minWidth": 110},
]


def layout(ctx: Context) -> html.Div:
    form = html.Div(
        [
            html.Div(
                dbc.RadioItems(
                    id="trade-side",
                    options=[{"label": text, "value": side.value} for side, text in SIDE_LABEL.items()],
                    value="buy",
                    inline=True,
                ),
                className="full",
            ),
            ui.field("Ticker", dbc.Input(id="trade-ticker", placeholder="PETR4", autocomplete="off"), "trade-ticker"),
            ui.field("Data", ui.date_input("trade-date"), "trade-date"),
            ui.field("Quantidade", dbc.Input(id="trade-quantity", inputmode="numeric"), "trade-quantity"),
            ui.field(
                "Preço unitário (R$)",
                dbc.Input(id="trade-price", placeholder="28,39", inputmode="decimal"),
                "trade-price",
            ),
            html.Div(
                [
                    dbc.Switch(id="trade-cash", label="Movimenta o caixa", value=True),
                    html.Div(
                        "Compra sai do caixa, venda entra. Desligue para posições que você já tinha.",
                        className="tile-note",
                    ),
                ],
                className="full",
            ),
        ],
        className="form-grid",
        **{"data-submit": "trade-save"},
    )
    return html.Div(
        [
            dcc.Store(id="trade-form"),
            ui.panel(
                html.Div(
                    [
                        dbc.Button("+ Operação", id="trade-new", color="primary"),
                        dbc.Button("Editar", id="trade-edit", color="primary", outline=True, disabled=True),
                        dbc.Button("Excluir", id="trade-delete", color="danger", outline=True, disabled=True),
                    ],
                    className="toolbar",
                ),
                ui.grid("trade-grid", COLUMNS),
            ),
            dbc.Modal(
                [
                    dbc.ModalHeader(dbc.ModalTitle(id="trade-title")),
                    dbc.ModalBody([html.Div(id="trade-error"), form]),
                    dbc.ModalFooter(
                        [
                            dbc.Button("Cancelar", id="trade-cancel", color="secondary", outline=True),
                            dbc.Button("Salvar", id="trade-save", color="primary"),
                        ]
                    ),
                ],
                id="trade-modal",
                is_open=False,
                centered=True,
            ),
        ],
        className="pt-3",
    )


def _cash_label(item: trades.TradeView, opening: cash.Opening | None) -> str:
    if not item.from_cash:
        return "Não"
    return "Antes do saldo" if opening and item.date < opening[0] else "Sim"


def register(app: Dash, ctx: Context) -> None:
    @app.callback(
        Output("trade-grid", "rowData"),
        Output("trade-grid", "selectedRows"),
        Input("changed", "data"),
        Input("trade-new", "id"),
    )
    def table(_changed: str, _mounted: str) -> tuple[Any, Any]:
        opening = cash.get_opening(ctx.db)
        rows = [
            {
                "key": str(item.ref.id),
                "id": item.ref.id,
                "epoch": item.ref.epoch,
                "version": item.ref.version,
                "date": item.date.isoformat(),
                "side": item.side.value,
                "side_label": SIDE_LABEL[item.side],
                "ticker": item.ticker,
                "is_index": False,
                "quantity": item.quantity,
                "price_e6": item.price_e6,
                "value": round(item.value),
                "from_cash": item.from_cash,
                "cash_label": _cash_label(item, opening),
            }
            for item in trades.list_trades(ctx.db)
        ]
        return rows, []

    @app.callback(
        Output("trade-edit", "disabled"),
        Output("trade-delete", "disabled"),
        Input("trade-grid", "selectedRows"),
    )
    def enable(rows: list[dict[str, Any]] | None) -> tuple[bool, bool]:
        return not rows, not rows

    @app.callback(
        Output("trade-modal", "is_open"),
        Output("trade-title", "children"),
        Output("trade-form", "data"),
        Output("trade-error", "children"),
        Output("trade-side", "value"),
        Output("trade-ticker", "value"),
        Output("trade-date", "value"),
        Output("trade-quantity", "value"),
        Output("trade-price", "value"),
        Output("trade-cash", "value"),
        Input("trade-new", "n_clicks"),
        Input("trade-edit", "n_clicks"),
        State("trade-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def open_form(new: int | None, edit: int | None, rows: list[dict[str, Any]] | None) -> tuple[Any, ...]:
        editing = callback.triggered_id == "trade-edit"
        ui.require_click(edit if editing else new)
        if editing:
            row = ui.selected(rows)
            return (
                True,
                "Editar operação",
                {"ref": {key: row[key] for key in ("epoch", "id", "version")}},
                None,
                row["side"],
                row["ticker"],
                row["date"],
                str(row["quantity"]),
                money.format_decimal_input(int(row["price_e6"]), 6),
                bool(row["from_cash"]),
            )
        form = {"epoch": ctx.db.state().epoch, "request": str(uuid.uuid4())}
        return True, "Nova operação", form, None, "buy", "", dates.today().isoformat(), "", "", True

    @app.callback(
        Output("trade-modal", "is_open", allow_duplicate=True),
        Output("trade-error", "children", allow_duplicate=True),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("trade-save", "n_clicks"),
        State("trade-form", "data"),
        State("trade-side", "value"),
        State("trade-ticker", "value"),
        State("trade-date", "value"),
        State("trade-quantity", "value"),
        State("trade-price", "value"),
        State("trade-cash", "value"),
        running=[(Output("trade-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save(
        clicks: int | None,
        form: dict[str, Any] | None,
        side: str,
        ticker: str | None,
        day: str | None,
        quantity: str | None,
        price: str | None,
        from_cash: bool,
    ) -> tuple[Any, ...]:
        ui.require_click(clicks)
        if not form:
            raise PreventUpdate
        try:
            data = trades.TradeInput(
                ticker,
                dates.parse_date(day),
                Side(side),
                money.parse_quantity(quantity),
                money.parse_price(price),
                bool(from_cash),
            )
            if form.get("ref"):
                trades.update_trade(ctx.db, Ref.from_data(form["ref"]), data)
            else:
                trades.create_trade(ctx.db, form.get("epoch", ""), form.get("request"), data)
        except DomainError as error:
            return no_update, ui.error_alert(error), no_update, no_update
        return False, None, ctx.db.state().token, ui.notice("Operação salva.")

    @app.callback(
        Output("trade-modal", "is_open", allow_duplicate=True),
        Input("trade-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def cancel(clicks: int | None) -> bool:
        ui.require_click(clicks)
        return False

    @app.callback(
        Output("confirm-request", "data", allow_duplicate=True),
        Input("trade-delete", "n_clicks"),
        State("trade-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def delete(clicks: int | None, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
        ui.require_click(clicks)
        row = ui.selected(rows)
        text = f"Excluir a operação de {row['side_label'].lower()} de {row['quantity']} {row['ticker']}?"
        return confirm.request("trade", text, row)
