from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

from sqlalchemy import select

from finn_book.db.engine import Database
from finn_book.db.models import Asset, PriceRow, SplitRow, TradeRow
from finn_book.domain import dates
from finn_book.domain.performance import Holding, Series, adjusted_series, rebase, time_weighted_index
from finn_book.domain.positions import Split, Trade
from finn_book.services.assets import INDEX, NO_SECTOR, index_weights
from finn_book.services.trades import to_split, to_trade

PERIODS = {
    "5d": "5 dias",
    "1m": "1 mês",
    "3m": "3 meses",
    "6m": "6 meses",
    "1y": "1 ano",
    "2y": "2 anos",
    "ytd": "No ano",
    "all": "Tudo",
}
# An index series may miss a long weekend at either end, not more.
COVERAGE = timedelta(days=10)
_MONTHS = {"1m": 1, "3m": 3, "6m": 6, "1y": 12, "2y": 24}


def period_start(key: str | None, anchor: date) -> date | None:
    if key == "5d":
        return anchor - timedelta(days=5)
    if key == "ytd":
        return date(anchor.year, 1, 1) - timedelta(days=1)
    if key in _MONTHS:
        return dates.months_before(anchor, _MONTHS[key])
    return None


@dataclass(frozen=True)
class PositionView:
    ticker: str
    sector: str
    quantity: int
    average: Fraction
    price_e6: Fraction
    priced_on: date | None
    cost: Fraction
    value: Fraction
    realized: Fraction
    change: float | None

    @property
    def unrealized(self) -> Fraction:
        return self.value - self.cost


@dataclass
class Portfolio:
    positions: list[PositionView] = field(default_factory=list)
    returns: Series = field(default_factory=list)
    benchmark: Series = field(default_factory=list)
    asset_returns: dict[str, Series] = field(default_factory=dict)
    sectors: list[tuple[str, float, float]] = field(default_factory=list)
    sectors_held: list[tuple[str, float, float]] = field(default_factory=list)
    as_of: date | None = None
    has_demo_prices: bool = False

    @property
    def value(self) -> Fraction:
        return sum((p.value for p in self.positions), Fraction(0))

    @property
    def cost(self) -> Fraction:
        return sum((p.cost for p in self.positions), Fraction(0))

    @property
    def realized(self) -> Fraction:
        return sum((p.realized for p in self.positions), Fraction(0))

    @property
    def unrealized(self) -> Fraction:
        return self.value - self.cost

    @property
    def open_positions(self) -> list[PositionView]:
        return [p for p in self.positions if p.quantity]


@dataclass
class _History:
    assets: dict[int, tuple[str, str | None]]
    trades: dict[int, list[Trade]]
    splits: dict[int, list[Split]]
    prices: dict[int, dict[date, int]]
    demo: bool

    def holdings(self) -> dict[int, Holding]:
        return {
            asset_id: Holding(trades, self.splits[asset_id], self.prices[asset_id])
            for asset_id, trades in self.trades.items()
        }


def _load(db: Database) -> _History:
    history = _History({}, defaultdict(list), defaultdict(list), defaultdict(dict), False)
    with db.read() as session:
        history.assets = {row.id: (row.ticker, row.sector) for row in session.scalars(select(Asset))}
        for trade in session.scalars(select(TradeRow)):
            history.trades[trade.asset_id].append(to_trade(trade))
        for split in session.scalars(select(SplitRow)):
            history.splits[split.asset_id].append(to_split(split))
        query = select(PriceRow.asset_id, PriceRow.date, PriceRow.close_e6, PriceRow.source)
        for asset_id, day, close, source in session.execute(query):
            history.prices[asset_id][day] = close
            history.demo = history.demo or source == "demo"
    return history


def _as_index(series: Series) -> Series:
    return [(day, value / series[0][1]) for day, value in series] if series else []


def _change_since(series: Series, start: date) -> Series:
    if not series or series[-1][0] < start:
        return []
    return rebase(_as_index(series), start)


def market_value(db: Database) -> Fraction:
    today = dates.today()
    return sum((h.value(today) for h in _load(db).holdings().values()), Fraction(0))


def build_portfolio(db: Database, period: str | None = "all") -> Portfolio:
    history = _load(db)
    holdings = history.holdings()
    result = Portfolio(has_demo_prices=history.demo)
    if not holdings:
        result.sectors = _compare_sectors({}, [])
        return result

    today = dates.today()
    first = min(t.date for h in holdings.values() for t in h.trades)
    # Periods end at the newest data, so stale quotes still draw a chart.
    anchor = max(
        max(t.date for h in holdings.values() for t in h.trades),
        max((max(h.prices) for h in holdings.values() if h.prices), default=first),
    )
    result.as_of = anchor
    start = period_start(period, anchor)
    if start is not None and start < first:
        start = None
    since = start or first

    result.returns = rebase(time_weighted_index(list(holdings.values())), start)
    for asset_id, (ticker, _) in history.assets.items():
        if ticker == INDEX:
            levels = adjusted_series(history.prices[asset_id], [])
            if len(levels) > 1 and levels[0][0] <= since + COVERAGE and levels[-1][0] >= anchor - COVERAGE:
                result.benchmark = _change_since(levels, since)

    for asset_id, holding in sorted(holdings.items(), key=lambda item: history.assets[item[0]][0]):
        ticker, sector = history.assets[asset_id]
        series = _change_since(adjusted_series(holding.prices, holding.splits), since)
        result.asset_returns[ticker] = series
        final = holding.timeline.at(today)
        result.positions.append(
            PositionView(
                ticker=ticker,
                sector=sector or NO_SECTOR,
                quantity=final.quantity,
                average=final.average,
                price_e6=holding.mark(today),
                priced_on=holding.marked_on(today),
                cost=final.cost,
                value=holding.value(today),
                realized=final.realized,
                change=series[-1][1] if len(series) > 1 else None,
            )
        )

    values: dict[str, float] = defaultdict(float)
    for position in result.open_positions:
        values[position.sector] += float(position.value)
    held = [position.ticker for position in result.open_positions]
    result.sectors = _compare_sectors(values, [])
    result.sectors_held = _compare_sectors(values, held)
    return result


def _compare_sectors(values: Mapping[str, float], only: Iterable[str]) -> list[tuple[str, float, float]]:
    """(sector, portfolio % by market value, IBOV %); `only` restricts the index to those tickers."""
    wanted = set(only)
    weights: dict[str, float] = defaultdict(float)
    for weight in index_weights():
        if not wanted or weight.ticker in wanted:
            weights[weight.sector] += weight.percent
    value_total, weight_total = sum(values.values()), sum(weights.values())
    return [
        (
            sector,
            values.get(sector, 0.0) * 100 / value_total if value_total else 0.0,
            weights.get(sector, 0.0) * 100 / weight_total if weight_total else 0.0,
        )
        for sector in sorted(set(values) | set(weights))
    ]
