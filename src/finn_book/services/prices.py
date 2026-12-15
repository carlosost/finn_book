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
from finn_book.domain.errors import ConflictError, DomainError, ValidationError
from finn_book.domain.money import MAX_CENTS, MAX_PRICE_E6
from finn_book.domain.positions import Split, replay, unadjust
from finn_book.market.base import QuoteError, QuoteProvider, Quotes
from finn_book.services.trades import check_timeline, to_split, to_trade

log = logging.getLogger(__name__)
MAX_CLOSE_E6 = MAX_PRICE_E6 * 10
RECENT_LIMIT = 2000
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
    cash_paid_on: date | None
    source: str


@dataclass(frozen=True)
class RefreshResult:
    ticker: str
    saved: int = 0
    error: str = ""


SeenSplit = tuple[int, int, int, date | None]


def _seen(row: SplitRow) -> SeenSplit:
    return row.numerator, row.denominator, row.cash_in_lieu_cents, row.cash_paid_on


def _check_payment(ex_date: date, cents: int, paid: date | None) -> None:
    if not cents:
        return
    if paid is None:
        raise ValidationError("Informe o dia em que o dinheiro das frações foi recebido.")
    if not ex_date <= paid <= dates.today():
        raise ValidationError("O recebimento das frações deve ficar entre a data ex e hoje.")


def list_prices(db: Database, asset_id: int | None) -> list[PriceView]:
    """Everything for one asset; only the most recent when mixing all of them."""
    with db.read() as session:
        query = select(PriceRow, Asset).join(Asset).order_by(PriceRow.date.desc(), Asset.ticker)
        query = query.limit(RECENT_LIMIT) if asset_id is None else query.where(PriceRow.asset_id == asset_id)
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
                row.cash_paid_on,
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
        current = session.get(PriceRow, (asset.id, day))
        if current and current.source == "manual" and current.close_e6 != close_e6:
            raise ConflictError("Já existe um preço manual diferente nesta data. Exclua-o antes de gravar outro.")
        statement = insert(PriceRow).values(asset_id=asset.id, date=day, close_e6=close_e6, source="manual")
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["asset_id", "date"],
                set_={"close_e6": close_e6, "source": "manual"},
            )
        )


def delete_price(db: Database, epoch: str, asset_id: int, day: date, seen_close_e6: int) -> None:
    with db.write(epoch) as session:
        if row := session.get(PriceRow, (asset_id, day)):
            if row.close_e6 != seen_close_e6:
                raise ConflictError("Este preço mudou em outra tela. Atualize antes de excluir.")
            session.delete(row)


def add_split(
    db: Database,
    epoch: str,
    asset_id: int | None,
    ex_date: date,
    numerator: int,
    denominator: int,
    cash_in_lieu_cents: int = 0,
    cash_paid_on: date | None = None,
) -> None:
    _check_past(ex_date)
    _check_payment(ex_date, cash_in_lieu_cents, cash_paid_on)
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
        new = Split(ex_date, numerator, denominator, cash_in_lieu_cents)
        known = [to_split(row) for row in session.scalars(select(SplitRow).where(SplitRow.asset_id == asset.id))]
        if twin := _same_event(known, new):
            raise ValidationError(
                f"O mesmo evento já está registrado em {dates.format_date(twin.ex_date)}. Exclua-o antes de corrigir."
            )
        if cash_in_lieu_cents and not _leaves_fraction(session, asset.id, known, new):
            raise ValidationError("Este evento não deixa frações na sua posição, então não há dinheiro a receber.")
        session.add(
            SplitRow(
                asset_id=asset.id,
                ex_date=ex_date,
                numerator=numerator,
                denominator=denominator,
                cash_in_lieu_cents=cash_in_lieu_cents,
                cash_paid_on=cash_paid_on if cash_in_lieu_cents else None,
                source="manual",
            )
        )
        check_timeline(session, asset.id)


def delete_split(db: Database, epoch: str, asset_id: int, ex_date: date, seen: SeenSplit) -> None:
    with db.write(epoch) as session:
        if row := session.get(SplitRow, (asset_id, ex_date)):
            if _seen(row) != seen:
                raise ConflictError("Este evento mudou em outra tela. Atualize antes de excluir.")
            session.delete(row)
            check_timeline(session, asset_id)


def _same_event(known: list[Split], event: Split) -> Split | None:
    return next(
        (
            other
            for other in known
            if other.ex_date != event.ex_date
            and other.ratio == event.ratio
            and abs(other.ex_date - event.ex_date) <= SAME_EVENT_WINDOW
        ),
        None,
    )


def _leaves_fraction(session: Session, asset_id: int, known: list[Split], event: Split) -> bool:
    # Only what came before: later sales may depend on this very event.
    rows = session.scalars(select(TradeRow).where(TradeRow.asset_id == asset_id, TradeRow.date < event.ex_date))
    earlier = [split for split in known if split.ex_date < event.ex_date]
    held = replay([to_trade(row) for row in rows], earlier).final.quantity
    return (held * event.ratio).denominator != 1


def update_split(
    db: Database,
    epoch: str,
    asset_id: int,
    ex_date: date,
    seen: SeenSplit,
    new_date: date,
    numerator: int,
    denominator: int,
    cash_in_lieu_cents: int,
    cash_paid_on: date | None = None,
) -> None:
    """In place, because deleting an event first is refused once its new shares have been sold."""
    _check_past(new_date)
    if not (0 < numerator <= 100_000 and 0 < denominator <= 100_000) or numerator == denominator:
        raise ValidationError("Proporção inválida: as quantidades antiga e nova devem ser diferentes.")
    if not 0 <= cash_in_lieu_cents <= MAX_CENTS:
        raise ValidationError("Valor de frações inválido.")
    with db.write(epoch) as session:
        row = session.get(SplitRow, (asset_id, ex_date))
        if row is None or _seen(row) != seen:
            raise ConflictError("Este evento mudou em outra tela. Atualize antes de editar.")
        others = [
            to_split(other)
            for other in session.scalars(select(SplitRow).where(SplitRow.asset_id == asset_id))
            if other.ex_date != ex_date
        ]
        new = Split(new_date, numerator, denominator, cash_in_lieu_cents)
        moved = new_date != ex_date
        changed = moved or new.ratio != Fraction(row.numerator, row.denominator)
        if changed and (any(o.ex_date == new_date for o in others) or _same_event(others, new)):
            raise ValidationError("Já existe um evento equivalente nessa data ou perto dela.")
        if cash_in_lieu_cents and not _leaves_fraction(session, asset_id, others, new):
            raise ValidationError("Este evento não deixa frações na sua posição, então não há dinheiro a receber.")
        # Cash already recorded may be left or put off the balance (it may have been booked as income).
        off_cash = cash_paid_on is None and row.cash_in_lieu_cents > 0
        if not off_cash:
            _check_payment(new_date, cash_in_lieu_cents, cash_paid_on)
        same_event = not moved and (numerator, denominator) == (row.numerator, row.denominator)
        source = row.source if same_event else "manual"
        session.delete(row)
        session.flush()
        session.add(
            SplitRow(
                asset_id=asset_id,
                ex_date=new_date,
                numerator=numerator,
                denominator=denominator,
                cash_in_lieu_cents=cash_in_lieu_cents,
                cash_paid_on=cash_paid_on if cash_in_lieu_cents else None,
                source=source,
            )
        )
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
    last_close = min(end, dates.last_closed_day())
    for day, close in quotes.closes:
        if start <= day <= last_close:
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

        _check_agreement([to_split(row) for row in known], splits)
        stored = {row.ex_date for row in known}
        for split in splits:
            if split.ex_date not in stored:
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


def _check_agreement(known: list[Split], reported: list[Split]) -> None:
    """The source's prices only make sense with the source's events, so any disagreement stops the refresh."""
    dated = {event.ex_date: event for event in known}
    for event in reported:
        when = dates.format_date(event.ex_date)
        if mine := dated.get(event.ex_date):
            if mine.ratio != event.ratio:
                raise QuoteError(
                    f"O evento de {when} está com proporção diferente da fonte "
                    f"({event.denominator} : {event.numerator}). Edite-o e atualize de novo."
                )
        elif twin := _same_event(known, event):
            raise QuoteError(
                f"O evento registrado em {dates.format_date(twin.ex_date)} consta na fonte em {when}. "
                "Edite a data do evento e atualize de novo."
            )
