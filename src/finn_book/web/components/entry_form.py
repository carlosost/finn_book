"""Create/edit an entry. Lives in the shell so "+ Receita" works on every page."""

import uuid
from collections.abc import Mapping
from typing import Any

import dash_bootstrap_components as dbc
from dash import Dash, Input, Output, State, dcc, html, no_update
from dash.exceptions import PreventUpdate

from finn_book.domain import dates, money
from finn_book.domain.errors import DomainError
from finn_book.services import cash, categories, entries
from finn_book.services.categories import Kind
from finn_book.services.common import Ref
from finn_book.web.context import Context
from finn_book.web.ui import date_input, error_alert, field, notice, require_click


def open_request(kind: Kind, row: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": kind.value, "row": dict(row) if row else None, "nonce": uuid.uuid4().hex}


def _options(ctx: Context, kind: Kind) -> list[dict[str, str]]:
    return [{"label": item.name, "value": str(item.id)} for item in categories.list_categories(ctx.db, kind)]


def _settled_label(kind: Kind) -> str:
    return "Já foi recebida" if kind is Kind.INCOME else "Já foi paga"


def layout() -> html.Div:
    kinds = dbc.RadioItems(
        id="entry-kind",
        options=[{"label": "Receita", "value": "income"}, {"label": "Despesa", "value": "expense"}],
        value="expense",
        inline=True,
    )
    body = html.Div(
        [
            html.Div(kinds, className="full"),
            field(
                "Valor (R$)",
                dbc.Input(id="entry-amount", placeholder="1.500,50", inputmode="decimal", autocomplete="off"),
                "entry-amount",
            ),
            field("Data", date_input("entry-date"), "entry-date"),
            field("Categoria", dbc.Select(id="entry-category", options=[]), "entry-category", "full"),
            html.Div(
                field(
                    "Nova categoria (opcional)",
                    dbc.InputGroup(
                        [
                            dbc.Input(id="entry-new-category", maxLength=categories.NAME_LIMIT),
                            dbc.Button("Criar", id="entry-add-category", color="secondary", outline=True),
                        ]
                    ),
                    "entry-new-category",
                ),
                className="full",
                **{"data-submit": "entry-add-category"},
            ),
            field(
                "Descrição (opcional)",
                dbc.Input(id="entry-description", maxLength=entries.DESCRIPTION_LIMIT),
                "entry-description",
                "full",
            ),
            dbc.Switch(id="entry-settled", label="Já foi paga", value=True),
            dbc.Switch(id="entry-fixed", label="Fixo (só um marcador, não se repete)", value=False),
        ],
        className="form-grid",
        **{"data-submit": "entry-save"},
    )
    return html.Div(
        [
            dcc.Store(id="entry-open"),
            dcc.Store(id="entry-form"),
            dcc.Store(id="entry-auto-pending"),
            dbc.Modal(
                [
                    dbc.ModalHeader(dbc.ModalTitle(id="entry-title")),
                    dbc.ModalBody([html.Div(id="entry-error"), body]),
                    dbc.ModalFooter(
                        [
                            dbc.Button("Cancelar", id="entry-cancel", color="secondary", outline=True),
                            dbc.Button("Salvar", id="entry-save", color="primary"),
                        ]
                    ),
                ],
                id="entry-modal",
                is_open=False,
                centered=True,
            ),
        ]
    )


def register(app: Dash, ctx: Context) -> None:  # noqa: C901 - a container of small callbacks
    def register_opener(button: str, kind: Kind) -> None:
        @app.callback(
            Output("entry-open", "data", allow_duplicate=True),
            Input(button, "n_clicks"),
            prevent_initial_call=True,
        )
        def open_new(clicks: int | None) -> dict[str, Any]:
            require_click(clicks)
            return open_request(kind)

    register_opener("new-income", Kind.INCOME)
    register_opener("new-expense", Kind.EXPENSE)

    @app.callback(
        Output("entry-modal", "is_open"),
        Output("entry-title", "children"),
        Output("entry-form", "data"),
        Output("entry-error", "children"),
        Output("entry-kind", "value"),
        Output("entry-category", "options"),
        Output("entry-category", "value"),
        Output("entry-amount", "value"),
        Output("entry-date", "value"),
        Output("entry-description", "value"),
        Output("entry-settled", "value"),
        Output("entry-fixed", "value"),
        Output("entry-new-category", "value"),
        Input("entry-open", "data"),
        prevent_initial_call=True,
    )
    def fill_form(data: dict[str, Any] | None) -> tuple[Any, ...]:
        if not data:
            raise PreventUpdate
        kind, row = Kind(data["kind"]), data["row"]
        # Read before the options: if a restore lands in between, saving is refused instead of mis-filed.
        epoch = ctx.db.state().epoch
        options = _options(ctx, kind)
        noun = "receita" if kind is Kind.INCOME else "despesa"
        if row:
            # The versions the user saw, so saving over someone else's change is refused.
            form = {"epoch": row["epoch"], "ref": {key: row[key] for key in ("epoch", "id", "version")}}
            values = (
                str(row["category_id"]),
                money.format_decimal_input(int(row["amount_cents"]), 2),
                row["date"],
                row["description"],
                bool(row["settled"]),
                bool(row["fixed"]),
            )
        else:
            form = {"epoch": epoch, "request": str(uuid.uuid4())}
            first = options[0]["value"] if options else ""
            values = (first, "", dates.today().isoformat(), "", True, False)
        form |= {"key": uuid.uuid4().hex, "today": dates.today().isoformat()}
        title = f"Editar {noun}" if row else f"Adicionar {noun}"
        hint = None if options else error_alert(f"Nenhuma categoria de {noun}. Crie uma abaixo.")
        return (True, title, form, hint, kind.value, options, *values, "")

    @app.callback(
        Output("entry-category", "options", allow_duplicate=True),
        Output("entry-category", "value", allow_duplicate=True),
        Output("entry-settled", "label"),
        Input("entry-kind", "value"),
        State("entry-category", "value"),
        prevent_initial_call=True,
    )
    def switch_kind(value: str, chosen: str | None) -> tuple[Any, Any, str]:
        kind = Kind(value)
        options = _options(ctx, kind)
        if str(chosen) not in {option["value"] for option in options}:
            chosen = options[0]["value"] if options else ""
        return options, chosen, _settled_label(kind)

    @app.callback(
        Output("entry-category", "options", allow_duplicate=True),
        Output("entry-category", "value", allow_duplicate=True),
        Output("entry-new-category", "value", allow_duplicate=True),
        Output("entry-error", "children", allow_duplicate=True),
        Output("changed", "data", allow_duplicate=True),
        Input("entry-add-category", "n_clicks"),
        State("entry-new-category", "value"),
        State("entry-kind", "value"),
        State("entry-form", "data"),
        running=[(Output("entry-add-category", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def add_category(clicks: int | None, name: str, value: str, form: dict[str, Any] | None) -> tuple[Any, ...]:
        require_click(clicks)
        kind = Kind(value)
        try:
            created = categories.add_category(ctx.db, (form or {}).get("epoch", ""), kind, name)
        except DomainError as error:
            return no_update, no_update, no_update, error_alert(error), no_update
        return _options(ctx, kind), str(created), "", None, ctx.db.state().token

    @app.callback(
        Output("entry-modal", "is_open", allow_duplicate=True),
        Output("entry-error", "children", allow_duplicate=True),
        Output("changed", "data", allow_duplicate=True),
        Output("notices", "children", allow_duplicate=True),
        Input("entry-save", "n_clicks"),
        State("entry-form", "data"),
        State("entry-amount", "value"),
        State("entry-date", "value"),
        State("entry-category", "value"),
        State("entry-description", "value"),
        State("entry-settled", "value"),
        State("entry-fixed", "value"),
        State("entry-kind", "value"),
        running=[(Output("entry-save", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def save(
        clicks: int | None,
        form: dict[str, Any] | None,
        amount: str | None,
        day: str | None,
        category: str | None,
        description: str | None,
        settled: bool,
        fixed: bool,
        kind: str | None,
    ) -> tuple[Any, ...]:
        require_click(clicks)
        if not form:
            raise PreventUpdate
        try:
            data = entries.EntryInput(
                category_id=int(category) if category and str(category).isdecimal() else None,
                date=dates.parse_date(day),
                amount_cents=money.parse_brl(amount),
                settled=bool(settled),
                fixed=bool(fixed),
                description=description or "",
                kind=Kind(kind) if kind in ("income", "expense") else None,
            )
            if form.get("ref"):
                entries.update_entry(ctx.db, Ref.from_data(form["ref"]), data)
            else:
                entries.create_entry(ctx.db, form.get("epoch", ""), form.get("request"), data)
        except DomainError as error:
            return no_update, error_alert(error), no_update, no_update
        message = "Lançamento salvo."
        opening = cash.get_opening(ctx.db)
        color = "success"
        if opening and data.settled and data.date < opening[0]:
            message += " É anterior ao saldo inicial, então não altera o caixa."
            color = "warning"  # stays until dismissed
        return False, None, ctx.db.state().token, notice(message, color)

    # In the browser, so it always sees the switch as it is now, however fast the date is typed.
    # A future date turns "paid" off; leaving the future undoes that, and only that, in the same form.
    app.clientside_callback(
        """function (day, form, paid, flipped) {
            const keep = window.dash_clientside.no_update;
            if (!day || !form) return [keep, keep];
            if (day > form.today) return paid ? [false, form.key] : [keep, keep];
            return flipped === form.key ? [true, null] : [keep, keep];
        }""",
        Output("entry-settled", "value", allow_duplicate=True),
        Output("entry-auto-pending", "data"),
        Input("entry-date", "value"),
        State("entry-form", "data"),
        State("entry-settled", "value"),
        State("entry-auto-pending", "data"),
        prevent_initial_call=True,
    )

    # Switching "paid" back on by hand while the date is in the future takes that decision over from the rule.
    app.clientside_callback(
        """function (paid, day, form) {
            const taken = paid && day && form && day > form.today;
            return taken ? null : window.dash_clientside.no_update;
        }""",
        Output("entry-auto-pending", "data", allow_duplicate=True),
        Input("entry-settled", "value"),
        State("entry-date", "value"),
        State("entry-form", "data"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("entry-modal", "is_open", allow_duplicate=True),
        Input("entry-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def cancel(clicks: int | None) -> bool:
        require_click(clicks)
        return False
