"""The cash balance: opening + settled entries + investment movements."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import CashOpening, Category, Entry, SplitRow, TradeRow
from finn_book.domain import dates
from finn_book.domain.errors import ConflictError, ValidationError
from finn_book.domain.money import MAX_CENTS
from finn_book.domain.positions import Side, cash_in_lieu
from finn_book.services.categories import Kind
from finn_book.services.trades import to_split, to_trade

Opening = tuple[date, int]


@dataclass(frozen=True)
class CashPosition:
    opening: Opening | None
    entries: int
    investments: int
    income_pending: int
    expense_pending: int

    @property
    def balance(self) -> int:
        return (self.opening[1] if self.opening else 0) + self.entries + self.investments

    @property
    def projected(self) -> int:
        return self.balance + self.income_pending - self.expense_pending


def opening_in(session: Session) -> Opening | None:
    row = session.get(CashOpening, 1)
    return (row.date, row.amount_cents) if row else None


def get_opening(db: Database) -> Opening | None:
    with db.read() as session:
        return opening_in(session)


def _check_seen(session: Session, seen: Opening | None) -> None:
    if opening_in(session) != seen:
        raise ConflictError("O saldo inicial mudou em outra tela. Recarregue a página antes de alterar.")


def set_opening(db: Database, epoch: str, day: date, cents: int, seen: Opening | None) -> None:
    if not dates.MIN_DATE <= day <= dates.today():
        raise ValidationError("A data do saldo inicial não pode ser futura nem inválida.")
    if type(cents) is not int or abs(cents) > MAX_CENTS:
        raise ValidationError("Saldo inicial fora do limite aceito.")
    with db.write(epoch) as session:
        _check_seen(session, seen)
        if row := session.get(CashOpening, 1):
            row.date, row.amount_cents = day, cents
        else:
            session.add(CashOpening(id=1, date=day, amount_cents=cents))


def clear_opening(db: Database, epoch: str, seen: Opening | None) -> None:
    with db.write(epoch) as session:
        _check_seen(session, seen)
        if row := session.get(CashOpening, 1):
            session.delete(row)


def cash_position(db: Database) -> CashPosition:
    today = dates.today()
    with db.read() as session:
        opening = opening_in(session)
        # The opening is the balance at the start of that day, so it already holds everything earlier.
        since = opening[0] if opening else dates.MIN_DATE

        settled, income_pending, expense_pending = 0, 0, 0
        query = select(Category.kind, Entry.date, Entry.settled, Entry.amount_cents).select_from(Entry).join(Category)
        for kind, day, paid, cents in session.execute(query):
            income = kind == Kind.INCOME
            if paid and day <= today:
                if day >= since:
                    settled += cents if income else -cents
            elif income:
                income_pending += cents
            else:
                expense_pending += cents

        rows: dict[int, list[TradeRow]] = defaultdict(list)
        for row in session.scalars(select(TradeRow)):
            rows[row.asset_id].append(row)
        moved = 0
        for asset_id, own in rows.items():
            stored = session.scalars(select(SplitRow).where(SplitRow.asset_id == asset_id)).all()
            events = [to_split(split) for split in stored]
            paid_on = {split.ex_date: split.cash_paid_on for split in stored}
            for row in own:
                if row.from_cash and since <= row.date <= today:
                    value = round(to_trade(row).value)  # each trade settles in whole centavos
                    moved += value if row.side == Side.SELL else -value
            for ex_date, received in cash_in_lieu([to_trade(row) for row in own], events):
                received_on = paid_on[ex_date]
                if received_on and since <= received_on <= today:
                    moved += received
        return CashPosition(opening, settled, moved, income_pending, expense_pending)
