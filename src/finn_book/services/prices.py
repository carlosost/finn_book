"""Manual prices and splits, plus the explicit quote refresh. Everything is stored as traded."""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import Asset, PriceRow, SplitRow, TradeRow
from finn_book.domain import dates
from finn_book.domain.errors import DomainError, ValidationError
from finn_book.domain.money import MAX_CENTS, MAX_PRICE_E6
from finn_book.domain.positions import unadjust
from finn_book.market.base import QuoteError, QuoteProvider, Quotes
from finn_book.services.trades import check_timeline

log = logging.getLogger(__name__)
MAX_CLOSE_E6 = MAX_PRICE_E6 * 10
SAME_EVENT_WINDOW = timedelta(days=10)
CENT_E6 = 10_000


@dataclass(frozen=True)
class PriceView:
    asset_id: int
    ticker: str
    is_index: bool
    date: date
    close_e6: int
    source: str


@dataclass(frozen=True)
class SplitView:
    asset_id: int
    ticker: str
    ex_date: date
    numerator: int
    denominator: int
    cash_in_lieu_cents: int
    source: str


@dataclass(frozen=True)
class RefreshResult:
    ticker: str
    saved: int = 0
    error: str = ""


def list_prices(db: Database, asset_id: int | None, limit: int = 2000) -> list[PriceView]:
    with db.read() as session:
        query = select(PriceRow, Asset).join(Asset).order_by(PriceRow.date.desc(), Asset.ticker).limit(limit)
        if asset_id is not None:
            query = query.where(PriceRow.asset_id == asset_id)
        return [
            PriceView(asset.id, asset.ticker, asset.kind == "index", row.date, row.close_e6, row.source)
            for row, asset in session.execute(query)
        ]


def list_splits(db: Database) -> list[SplitView]:
    with db.read() as session:
        query = select(SplitRow, Asset).join(Asset).order_by(SplitRow.ex_date.desc(), Asset.ticker)
        return [
            SplitView(
                asset.id,
                asset.ticker,
                row.ex_date,
                row.numerator,
                row.denominator,
                row.cash_in_lieu_cents,
                row.source,
            )
            for row, asset in session.execute(query)
        ]


def _check_past(day: date) -> None:
    if not dates.MIN_DATE <= day <= dates.today():
        raise ValidationError("A data não pode ser futura nem inválida.")


def _asset(session: Session, asset_id: int | None) -> Asset:
    row = session.get(Asset, asset_id) if asset_id is not None else None
    if row is None:
        raise ValidationError("Escolha um ativo.")
    return row


def set_price(db: Database, epoch: str, asset_id: int | None, day: date, close_e6: int) -> None:
    _check_past(day)
    if type(close_e6) is not int or not 0 < close_e6 <= MAX_CLOSE_E6:
        raise ValidationError("Preço inválido.")
    with db.write(epoch) as session:
        asset = _asset(session, asset_id)
        statement = insert(PriceRow).values(asset_id=asset.id, date=day, close_e6=close_e6, source="manual")
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["asset_id", "date"],
                set_={"close_e6": close_e6, "source": "manual"},
            )
        )


def delete_price(db: Database, epoch: str, asset_id: int, day: date) -> None:
    with db.write(epoch) as session:
        if row := session.get(PriceRow, (asset_id, day)):
            session.delete(row)


def add_split(
    db: Database,
    epoch: str,
    asset_id: int | None,
    ex_date: date,
    numerator: int,
    denominator: int,
    cash_in_lieu_cents: int = 0,
) -> None:
    _check_past(ex_date)
    if not (0 < numerator <= 100_000 and 0 < denominator <= 100_000) or numerator == denominator:
        raise ValidationError("Proporção inválida: as quantidades antiga e nova devem ser diferentes.")
    if not 0 <= cash_in_lieu_cents <= MAX_CENTS:
        raise ValidationError("Valor de frações inválido.")
    with db.write(epoch) as session:
        asset = _asset(session, asset_id)
        if asset.kind == "index":
            raise ValidationError("Índices não têm desdobramento.")
        if session.get(SplitRow, (asset.id, ex_date)):
            raise ValidationError("Já existe um evento para este ativo nesta data. Exclua-o antes.")
        session.add(
            SplitRow(
                asset_id=asset.id,
                ex_date=ex_date,
                numerator=numerator,
                denominator=denominator,
                cash_in_lieu_cents=cash_in_lieu_cents,
                source="manual",
            )
        )
        check_timeline(session, asset.id)


def delete_split(db: Database, epoch: str, asset_id: int, ex_date: date) -> None:
    with db.write(epoch) as session:
        if row := session.get(SplitRow, (asset_id, ex_date)):
            session.delete(row)
            check_timeline(session, asset_id)


def refresh_quotes(db: Database, provider: QuoteProvider) -> list[RefreshResult]:
    """Only ever called from an explicit user action. Each ticker succeeds or fails as a whole."""
    end = dates.today()
    epoch = db.state().epoch
    with db.read() as session:
        query = select(Asset.id, Asset.ticker, func.min(TradeRow.date)).join(TradeRow).group_by(Asset.id)
        held = session.execute(query).all()
        targets = [(asset_id, ticker, False, first) for asset_id, ticker, first in held]
        if held:
            first_trade = min(first for _, _, first in held)
            for index in session.scalars(select(Asset).where(Asset.kind == "index")):
                targets.append((index.id, index.ticker, True, first_trade))

    results = []
    for asset_id, ticker, is_index, first in targets:
        start = first - timedelta(days=7)
        try:
            quotes = provider.fetch(ticker, is_index=is_index, start=start, end=end)  # no transaction open
            saved = _store(db, epoch, asset_id, quotes, start, end)
            results.append(RefreshResult(ticker, saved=saved))
        except DomainError as error:
            results.append(RefreshResult(ticker, error=str(error)))
        except Exception:
            log.exception("quote refresh failed for %s", ticker)
            results.append(RefreshResult(ticker, error="Falha inesperada. Nada foi alterado."))
    return results


def _to_tick(price_e6: Fraction) -> int:
    """B3 trades in centavos; anything finer is float noise from the provider (47.400002)."""
    return round(price_e6 / CENT_E6) * CENT_E6 if price_e6 >= CENT_E6 else round(price_e6)


def _store(db: Database, epoch: str, asset_id: int, quotes: Quotes, start: date, end: date) -> int:
    splits = [split for split in quotes.splits if start <= split.ex_date <= end]
    nominal: dict[date, int] = {}
    for day, close in quotes.closes:
        if start <= day <= end:
            value = _to_tick(unadjust(close, day, splits) * Fraction(1_000_000))
            if not 0 < value <= MAX_CLOSE_E6:
                raise QuoteError("Cotação fora do intervalo aceito. Nada foi alterado.")
            nominal[day] = value
    if not nominal:
        raise QuoteError("A fonte não retornou preços. Nada foi alterado.")

    with db.write(epoch) as session:
        known = list(session.scalars(select(SplitRow).where(SplitRow.asset_id == asset_id)))
        reported = {split.ex_date for split in splits}
        if any(row.source == "yahoo" and row.ex_date >= start and row.ex_date not in reported for row in known):
            raise QuoteError("Um desdobramento conhecido sumiu da fonte. Nada foi alterado.")

        for split in splits:
            already = any(
                row.ex_date == split.ex_date
                or (
                    row.source == "manual"
                    and abs(row.ex_date - split.ex_date) <= SAME_EVENT_WINDOW
                    and Fraction(row.numerator, row.denominator) == split.ratio
                )
                for row in known
            )
            if not already:
                session.add(
                    SplitRow(
                        asset_id=asset_id,
                        ex_date=split.ex_date,
                        numerator=split.numerator,
                        denominator=split.denominator,
                        cash_in_lieu_cents=0,
                        source="yahoo",
                    )
                )
        manual = set(
            session.scalars(select(PriceRow.date).where(PriceRow.asset_id == asset_id, PriceRow.source == "manual"))
        )
        values = [
            {"asset_id": asset_id, "date": day, "close_e6": value, "source": "yahoo"}
            for day, value in nominal.items()
            if day not in manual
        ]
        if values:
            statement = insert(PriceRow)
            statement = statement.on_conflict_do_update(
                index_elements=["asset_id", "date"],
                set_={"close_e6": statement.excluded.close_e6, "source": "yahoo"},
            )
            session.execute(statement, values)
        check_timeline(session, asset_id)
        return len(values)
