"""Small building blocks shared by every page."""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import dash_ag_grid as dag
import dash_bootstrap_components as dbc
from dash import dcc, html
from dash.exceptions import PreventUpdate

GRID_TEXT = {
    "noRowsToShow": "Nenhum registro",
    "page": "Página",
    "of": "de",
    "to": "a",
    "firstPage": "Primeira página",
    "previousPage": "Página anterior",
    "nextPage": "Próxima página",
    "lastPage": "Última página",
    "pageSizeSelectorLabel": "Por página:",
    "filterOoo": "Filtrar...",
    "contains": "Contém",
    "notContains": "Não contém",
    "equals": "Igual",
    "notEqual": "Diferente",
    "startsWith": "Começa com",
    "endsWith": "Termina com",
    "blank": "Vazio",
    "notBlank": "Preenchido",
    "andCondition": "E",
    "orCondition": "OU",
    "loadingOoo": "Carregando...",
    "ariaRowSelect": "Selecione com espaço",
    "selectionColumnHeaderName": "Seleção",
}
MONEY: dict[str, Any] = {"valueFormatter": {"function": "brl(params.value)"}, "type": "rightAligned"}
DATE: dict[str, Any] = {"valueFormatter": {"function": "dmy(params.value)"}}
PRICE: dict[str, Any] = {
    "valueFormatter": {"function": "price(params.value, params.data.is_index)"},
    "type": "rightAligned",
}
QUANTITY: dict[str, Any] = {"valueFormatter": {"function": "qty(params.value)"}, "type": "rightAligned"}
PERCENT: dict[str, Any] = {"valueFormatter": {"function": "pct(params.value)"}, "type": "rightAligned"}


def require_click(clicks: int | None) -> None:
    """Dash also fires when a button is mounted; only a real click may act."""
    if not clicks:
        raise PreventUpdate


def field(label: str, control: Any, control_id: str, class_name: str = "") -> html.Div:
    return html.Div([dbc.Label(label, html_for=control_id, className="mb-1"), control], className=class_name)


def date_input(component_id: str, value: str = "", **kwargs: Any) -> dbc.Input:
    return dbc.Input(id=component_id, type="date", value=value, min="1900-01-01", max="2100-12-31", **kwargs)


def page(title: str, *children: Any) -> html.Div:
    return html.Div([html.H1(title, className="page-title"), *children])


def panel(*children: Any, title: str | None = None, class_name: str = "") -> html.Section:
    heading = [html.H2(title, className="section-title")] if title else []
    return html.Section([*heading, *children], className=f"panel {class_name}".strip())


def tile(label: str, value: str, note: str = "", tone: str = "") -> html.Div:
    return html.Div(
        [
            html.Div(label, className="tile-label"),
            html.Div(value, className=f"tile-value {tone}".strip()),
            html.Div(note, className="tile-note") if note else None,
        ],
        className="tile",
    )


def empty(message: str) -> html.P:
    return html.P(message, className="empty")


def notice(message: str, color: str = "success") -> html.Div:
    # A fresh key remounts the alert; otherwise a dismissed one would stay hidden.
    alert = dbc.Alert(message, color=color, dismissable=True, duration=6000 if color == "success" else None)
    return html.Div(alert, key=uuid.uuid4().hex, role="status")


def error_alert(message: object) -> html.Div:
    alert = dbc.Alert(str(message), color="danger", className="py-2 mb-2")
    return html.Div(alert, key=uuid.uuid4().hex, role="alert")


def graph(component_id: str, label: str) -> html.Div:
    chart = dcc.Graph(id=component_id, config={"displayModeBar": False, "responsive": True}, style={"height": "320px"})
    return html.Div(chart, role="figure", **{"aria-label": label})


def grid(component_id: str, columns: Sequence[Mapping[str, Any]], *, selectable: bool = True) -> dag.AgGrid:
    options: dict[str, Any] = {
        "domLayout": "autoHeight",
        "pagination": True,
        "paginationPageSize": 15,
        "paginationPageSizeSelector": False,
        "localeText": GRID_TEXT,
        "suppressCellFocus": False,
        "accentedSort": True,
    }
    if selectable:
        options["rowSelection"] = {"mode": "singleRow", "checkboxes": True, "enableClickSelection": True}
        options["selectionColumnDef"] = {"width": 48, "minWidth": 48, "maxWidth": 48, "resizable": False}
    return dag.AgGrid(
        id=component_id,
        columnDefs=list(columns),
        rowData=[],
        selectedRows=[],
        getRowId="params.data.key",
        defaultColDef={
            "resizable": True,
            "sortable": True,
            "minWidth": 106,
            "flex": 1,
            "wrapHeaderText": True,
            "autoHeaderHeight": True,
        },
        dashGridOptions=options,
        style={"height": None, "width": "100%"},
    )


def selected(rows: Sequence[Mapping[str, Any]] | None) -> Mapping[str, Any]:
    if not rows:
        raise PreventUpdate
    return rows[0]
