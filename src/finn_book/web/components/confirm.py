"""One confirmation dialog; the record is captured when the dialog opens, not when it is confirmed."""

import uuid
from collections.abc import Callable, Mapping
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update

from finn_book.domain import dates
from finn_book.domain.errors import DomainError, ValidationError
from finn_book.services import categories, entries, prices, trades
from finn_book.services.common import Ref
from finn_book.web.context import Context
from finn_book.web.ui import error_alert, notice, require_click


def request(action: str, text: str, target: Mapping[str, Any]) -> dict[str, Any]:
    # The nonce lets the same record be asked about again after the dialog was dismissed.
    return {"action": action, "text": text, "target": dict(target), "nonce": uuid.uuid4().hex}


def layout() -> html.Div:
    return html.Div(
        [
            dcc.Store(id="confirm-request"),
            dbc.Modal(
                [
                    dbc.ModalHeader(dbc.ModalTitle("Confirmar exclusão")),
                    dbc.ModalBody([html.Div(id="confirm-error"), html.P(id="confirm-text", className="mb-0")]),
                    dbc.ModalFooter(
                        [
                            dbc.Button("Cancelar", id="confirm-cancel", color="secondary", outline=True),
                            dbc.Button("Excluir", id="confirm-ok", color="danger"),
                        ]
                    ),
                ],
                id="confirm-modal",
                is_open=False,
                centered=True,
            ),
        ]
    )


def register(app: Dash, ctx: Context) -> None:
    actions: dict[str, Callable[[Mapping[str, Any]], None]] = {
        "entry": lambda t: entries.delete_entry(ctx.db, Ref.from_data(t)),
        "category": lambda t: categories.delete_category(ctx.db, Ref.from_data(t)),
        "trade": lambda t: trades.delete_trade(ctx.db, Ref.from_data(t)),
        "price": lambda t: prices.delete_price(
            ctx.db, str(t["epoch"]), int(t["asset_id"]), dates.parse_date(t["date"]), int(t["close_e6"])
        ),
        "split": lambda t: prices.delete_split(
            ctx.db,
            str(t["epoch"]),
            int(t["asset_id"]),
            dates.parse_date(t["date"]),
            (
                int(t["numerator"]),
                int(t["denominator"]),
                int(t["cash"]),
                dates.parse_date(t["paid_on"]) if t["paid_on"] else None,
            ),
        ),
    }

    @app.callback(
        Output("confirm-modal", "is_open"),
        Output("confirm-text", "children"),
        Output("confirm-error", "children"),
        Input("confirm-request", "data"),
        prevent_initial_call=True,
    )
    def open_dialog(data: dict[str, Any] | None) -> tuple[Any, Any, Any]:
        if not data:
            return no_update, no_update, no_update
        return True, data["text"], None

    @app.callback(
        Output("confirm-modal", "is_open", allow_duplicate=True),
        Output("confirm-request", "data", allow_duplicate=True),
        Input("confirm-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def cancel(clicks: int | None) -> tuple[bool, None]:
        require_click(clicks)
        return False, None

    @app.callback(
        Output("confirm-modal", "is_open", allow_duplicate=True),
        Output("confirm-error", "children", allow_duplicate=True),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("confirm-ok", "n_clicks"),
        State("confirm-request", "data"),
        running=[(Output("confirm-ok", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def confirm(clicks: int | None, data: dict[str, Any] | None) -> tuple[Any, Any, Any, Any]:
        require_click(clicks)
        try:
            action = actions.get(data["action"]) if data else None
            if not action or not data:
                raise ValidationError("Nada selecionado para excluir.")
            action(data["target"])
        except DomainError as error:
            return no_update, error_alert(error), ctx.db.state().token, no_update
        return False, None, ctx.db.state().token, notice("Excluído.")
