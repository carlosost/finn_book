from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import Asset, Meta, SplitRow, TradeRow
from finn_book.domain import dates
from finn_book.domain.errors import ConflictError, ValidationError
from finn_book.domain.money import MAX_PRICE_E6, MAX_QUANTITY
from finn_book.domain.positions import Side, Split, Trade, replay
from finn_book.services.assets import get_or_create, normalize_ticker
from finn_book.services.common import Ref, check_request_id, locate


@dataclass(frozen=True)
class TradeInput:
    ticker: str | None
    date: date
    side: Side
    quantity: int
    price_e6: int
    from_cash: bool = True


@dataclass(frozen=True)
class TradeView:
    ref: Ref
    ticker: str
    date: date
    side: Side
    quantity: int
    price_e6: int
    from_cash: bool

    @property
    def value(self) -> Fraction:
        return Trade(self.ref.id, self.date, self.side, self.quantity, self.price_e6).value


def to_trade(row: TradeRow) -> Trade:
    return Trade(row.id, row.date, Side(row.side), row.quantity, row.price_e6)


def to_split(row: SplitRow) -> Split:
    return Split(row.ex_date, row.numerator, row.denominator, row.cash_in_lieu_cents)


def check_timeline(session: Session, asset_id: int) -> None:
    """Raise, and so roll back, if this asset's history would ever be oversold."""
    session.flush()
    replay(
        [to_trade(row) for row in session.scalars(select(TradeRow).where(TradeRow.asset_id == asset_id))],
        [to_split(row) for row in session.scalars(select(SplitRow).where(SplitRow.asset_id == asset_id))],
    )


def _validated(data: TradeInput) -> TradeInput:
    ticker = normalize_ticker(data.ticker)
    if not dates.MIN_DATE <= data.date <= dates.today():
        raise ValidationError("A data da operação não pode ser futura nem inválida.")
    if type(data.quantity) is not int or not 0 < data.quantity <= MAX_QUANTITY:
        raise ValidationError("Quantidade inválida.")
    if type(data.price_e6) is not int or not 0 < data.price_e6 <= MAX_PRICE_E6:
        raise ValidationError("Preço inválido.")
    return TradeInput(ticker, data.date, Side(data.side), data.quantity, data.price_e6, bool(data.from_cash))


def create_trade(db: Database, epoch: str, request_id: str | None, data: TradeInput) -> int:
    request = check_request_id(request_id)
    data = _validated(data)
    with db.write(epoch) as session:
        existing = session.scalar(select(TradeRow).where(TradeRow.request_id == request))
        if existing:
            saved = TradeInput(
                existing.asset.ticker,
                existing.date,
                Side(existing.side),
                existing.quantity,
                existing.price_e6,
                existing.from_cash,
            )
            if saved != data:
                raise ConflictError("Esta operação já foi salva. Edite-a na lista de operações.")
            return existing.id
        asset = get_or_create(session, str(data.ticker))
        row = TradeRow(
            asset_id=asset.id,
            date=data.date,
            side=data.side.value,
            quantity=data.quantity,
            price_e6=data.price_e6,
            request_id=request,
            version=1,
            from_cash=data.from_cash,
        )
        session.add(row)
        check_timeline(session, asset.id)
        return row.id


def update_trade(db: Database, ref: Ref, data: TradeInput) -> None:
    data = _validated(data)
    with db.write(ref.epoch) as session:
        row = locate(session, TradeRow, ref)
        previous = row.asset_id
        row.asset = get_or_create(session, str(data.ticker))
        row.date, row.side = data.date, data.side.value
        row.quantity, row.price_e6 = data.quantity, data.price_e6
        row.from_cash = data.from_cash
        row.version += 1
        session.flush()
        for asset_id in {previous, row.asset_id}:
            check_timeline(session, asset_id)


def delete_trade(db: Database, ref: Ref) -> None:
    with db.write(ref.epoch) as session:
        if session.get(TradeRow, ref.id) is None:
            return
        row = locate(session, TradeRow, ref)
        asset_id = row.asset_id
        session.delete(row)
        check_timeline(session, asset_id)


def list_trades(db: Database) -> list[TradeView]:
    with db.read() as session:
        epoch = session.get_one(Meta, 1).epoch
        query = select(TradeRow, Asset).join(Asset).order_by(TradeRow.date.desc(), TradeRow.id.desc())
        return [
            TradeView(
                Ref(epoch, row.id, row.version),
                asset.ticker,
                row.date,
                Side(row.side),
                row.quantity,
                row.price_e6,
                row.from_cash,
            )
            for row, asset in session.execute(query)
        ]
