"""Figures. Colour follows the entity: income blue, expense orange, result aqua."""

from collections.abc import Sequence
from datetime import date

import plotly.graph_objects as go

from finn_book.domain.money import format_brl, format_percent
from finn_book.domain.performance import Series

# Validated categorical order for each surface; the order is what keeps it colour-blind safe.
PALETTE = {
    False: ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"),
    True: ("#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"),
}
INK = {False: ("#0b0b0b", "#52514e", "#e1e0d9", "#fcfcfb"), True: ("#f0efec", "#c3c2b7", "#2c2c2a", "#1a1a19")}
INCOME, EXPENSE, RESULT = 0, 1, 2
MAX_SERIES = 8


def _base(dark: bool, *, legend: bool = False) -> go.Figure:
    primary, secondary, line, surface = INK[dark]
    figure = go.Figure()
    figure.update_layout(
        template="none",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": 'system-ui, -apple-system, "Segoe UI", sans-serif', "color": secondary, "size": 12},
        margin={"l": 8, "r": 8, "t": 36 if legend else 8, "b": 8},
        separators=",.",
        showlegend=legend,
        legend={"orientation": "h", "x": 0, "y": 1.02, "yanchor": "bottom", "font": {"color": primary}},
        hoverlabel={"bgcolor": surface, "bordercolor": line, "font": {"color": primary}},
        hovermode="x unified",
        barcornerradius=4,
    )
    axis = {"automargin": True, "gridcolor": line, "linecolor": line, "zerolinecolor": line, "tickcolor": line}
    figure.update_xaxes(**axis, showgrid=False)
    figure.update_yaxes(**axis)
    return figure


def message(text: str, dark: bool) -> go.Figure:
    figure = _base(dark)
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False)
    figure.add_annotation(text=text, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper")
    return figure


def cash_flow(months: Sequence[tuple[date, int, int]], dark: bool) -> go.Figure:
    if not months:
        return message("Sem lançamentos neste filtro", dark)
    figure = _base(dark, legend=True)
    labels = [f"{month:%m}<br>{month:%Y}" for month, _, _ in months]
    income, expense = [row[1] for row in months], [row[2] for row in months]
    for slot, name, values in ((INCOME, "Receitas", income), (EXPENSE, "Despesas", expense)):
        figure.add_bar(
            name=name,
            x=labels,
            y=[value / 100 for value in values],
            marker_color=PALETTE[dark][slot],
            hovertemplate="R$ %{y:,.2f}",
        )
    figure.update_layout(barmode="group", bargap=0.3, bargroupgap=0.1)
    figure.update_xaxes(type="category", nticks=12, tickangle=0)
    figure.update_yaxes(tickprefix="R$ ", tickformat=",.0f")
    return figure


def accumulated(points: Sequence[tuple[date, int, int, int]], dark: bool) -> go.Figure:
    if not points:
        return message("Sem lançamentos neste filtro", dark)
    figure = _base(dark, legend=True)
    lines = (
        (INCOME, "Receitas", [point[1] for point in points]),
        (EXPENSE, "Despesas", [point[2] for point in points]),
        (RESULT, "Resultado", [point[3] for point in points]),
    )
    for slot, name, values in lines:
        figure.add_scatter(
            name=name,
            x=[point[0].isoformat() for point in points],
            y=[value / 100 for value in values],
            mode="lines+markers" if len(points) == 1 else "lines",
            line={"width": 2, "color": PALETTE[dark][slot]},
            hovertemplate="R$ %{y:,.2f}",
        )
    figure.update_xaxes(hoverformat="%d/%m/%Y", tickformat="%d/%m<br>%Y", nticks=5, tickangle=0)
    figure.update_yaxes(tickprefix="R$ ", tickformat=",.0f")
    return figure


def ranked(items: Sequence[tuple[str, int]], slot: int, dark: bool) -> go.Figure:
    if not items:
        return message("Sem lançamentos neste filtro", dark)
    shown = list(items)
    if len(shown) > 10:
        shown = [*shown[:9], ("Demais categorias", sum(value for _, value in shown[9:]))]
    shown.reverse()
    figure = _base(dark)
    figure.add_bar(
        orientation="h",
        x=[value / 100 for _, value in shown],
        y=[name for name, _ in shown],
        text=[format_brl(value) for _, value in shown],
        textposition="outside",
        cliponaxis=False,
        marker_color=PALETTE[dark][slot],
        hovertemplate="%{y}: %{text}<extra></extra>",
    )
    figure.update_layout(hovermode="closest", bargap=0.65 if len(shown) < 5 else 0.4, margin={"r": 24})
    # Room for the label at the end of the longest bar.
    figure.update_xaxes(visible=False, range=[0, max(value for _, value in shown) / 100 * 1.65])
    figure.update_yaxes(showgrid=False, type="category", ticksuffix="  ")
    return figure


def returns(series: Sequence[tuple[str, int, Series]], dark: bool) -> go.Figure:
    """`series` holds (name, fixed colour slot, points); slots past eight add a dash pattern."""
    drawn = [(name, slot, points) for name, slot, points in series if points][:MAX_SERIES]
    if not drawn:
        return message("Sem cotações neste período", dark)
    figure = _base(dark, legend=True)
    for name, slot, points in drawn:
        figure.add_scatter(
            name=name,
            x=[day.isoformat() for day, _ in points],
            y=[value for _, value in points],
            mode="lines+markers" if len(points) == 1 else "lines",
            line={
                "width": 2,
                "color": PALETTE[dark][slot % MAX_SERIES],
                "dash": ("solid", "dash", "dot")[slot // MAX_SERIES % 3],
            },
            hovertemplate="%{y:.2f}%",
        )
        if len(drawn) <= 2:
            day, value = points[-1]
            figure.add_annotation(
                x=day.isoformat(), y=value, text=format_percent(value), showarrow=False, xanchor="left", xshift=4
            )
    if len(drawn) <= 2:
        figure.update_layout(margin={"r": 64})
    figure.update_xaxes(hoverformat="%d/%m/%Y", tickformat="%d/%m<br>%Y", nticks=5, tickangle=0)
    figure.update_yaxes(ticksuffix="%")
    return figure


def sectors(rows: Sequence[tuple[str, float, float]], dark: bool) -> go.Figure:
    if not rows:
        return message("Sem posições", dark)
    ordered = sorted(rows, key=lambda row: (row[1], row[2]))
    figure = _base(dark, legend=True)
    for slot, name in ((1, "IBOV (referência)"), (0, "Carteira")):
        figure.add_bar(
            orientation="h",
            name=name,
            y=[row[0] for row in ordered],
            x=[row[slot + 1] for row in ordered],
            marker_color=PALETTE[dark][slot],
            hovertemplate="%{x:.2f}%",
        )
    figure.update_layout(barmode="group", hovermode="y unified", bargap=0.3, bargroupgap=0.1)
    figure.update_layout(legend_traceorder="reversed")
    figure.update_xaxes(ticksuffix="%", showgrid=True, nticks=4, tickangle=0)
    figure.update_yaxes(showgrid=False, type="category", ticksuffix="  ")
    return figure
