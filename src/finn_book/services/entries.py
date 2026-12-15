from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import ColumnElement, and_, not_, select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import CashOpening, Category, Entry, Meta
from finn_book.domain.dates import MAX_DATE, MIN_DATE, Period, format_date, today
from finn_book.domain.errors import ConflictError, ValidationError
from finn_book.domain.money import MAX_CENTS
from finn_book.services.categories import Kind
from finn_book.services.common import Ref, check_request_id, clean_text, locate

DESCRIPTION_LIMIT = 200


@dataclass(frozen=True)
class EntryInput:
    category_id: int | None
    date: date
    amount_cents: int
    settled: bool
    fixed: bool
    description: str = ""
    # What the form said; the category has to agree.
    kind: Kind | None = field(default=None, compare=False)


@dataclass(frozen=True)
class EntryFilter:
    period: Period = Period()
    kind: Kind | None = None
    category_ids: tuple[int, ...] = ()
    settled: bool | None = None
    fixed: bool | None = None

    def clauses(self) -> list[ColumnElement[bool]]:
        found: list[ColumnElement[bool]] = []
        if self.period.start:
            found.append(Entry.date >= self.period.start)
        if self.period.end:
            found.append(Entry.date <= self.period.end)
        if self.kind:
            found.append(Category.kind == self.kind.value)
        if self.category_ids:
            found.append(Entry.category_id.in_(self.category_ids))
        if self.settled is not None:
            happened = and_(Entry.settled, Entry.date <= today())
            found.append(happened if self.settled else not_(happened))
        if self.fixed is not None:
            found.append(Entry.fixed == self.fixed)
        return found


@dataclass(frozen=True)
class EntryView:
    ref: Ref
    kind: Kind
    category_id: int
    category: str
    date: date
    amount_cents: int
    settled: bool
    fixed: bool
    description: str


def _validated(data: EntryInput) -> tuple[EntryInput, int]:
    if data.category_id is None:
        raise ValidationError("Escolha uma categoria.")
    if type(data.amount_cents) is not int or not 0 < data.amount_cents <= MAX_CENTS:
        raise ValidationError("O valor deve ser maior que zero e estar dentro do limite aceito.")
    if not MIN_DATE <= data.date <= MAX_DATE:
        raise ValidationError("Data inválida.")
    if data.settled:
        _check_not_future(data.date)
    text = clean_text(data.description, DESCRIPTION_LIMIT, "descrição")
    cleaned = EntryInput(
        data.category_id, data.date, data.amount_cents, bool(data.settled), bool(data.fixed), text, data.kind
    )
    return cleaned, data.category_id


def _check_not_future(day: date) -> None:
    if day > today():
        raise ValidationError(
            "Um lançamento com data futura não pode estar pago nem recebido. Deixe-o pendente ou use a data de hoje."
        )


def _check_category(session: Session, category_id: int, kind: Kind | None) -> None:
    category = session.get(Category, category_id)
    if category is None:
        raise ValidationError("A categoria escolhida não existe mais.")
    if kind and category.kind != kind.value:
        raise ValidationError("A categoria não é desse tipo de lançamento. Escolha-a de novo.")


def create_entry(db: Database, epoch: str, request_id: str | None, data: EntryInput) -> int:
    request = check_request_id(request_id)
    data, category_id = _validated(data)
    with db.write(epoch) as session:
        existing = session.scalar(select(Entry).where(Entry.request_id == request))
        if existing:
            saved = EntryInput(
                existing.category_id,
                existing.date,
                existing.amount_cents,
                existing.settled,
                existing.fixed,
                existing.description,
            )
            if saved != data:
                raise ConflictError("Este lançamento já foi salvo. Edite-o na lista de lançamentos.")
            return existing.id
        _check_category(session, category_id, data.kind)
        row = Entry(
            category_id=category_id,
            date=data.date,
            amount_cents=data.amount_cents,
            settled=data.settled,
            fixed=data.fixed,
            description=data.description,
            request_id=request,
            version=1,
        )
        session.add(row)
        session.flush()
        return row.id


def update_entry(db: Database, ref: Ref, data: EntryInput) -> None:
    data, category_id = _validated(data)
    with db.write(ref.epoch) as session:
        row = locate(session, Entry, ref)
        _check_category(session, category_id, data.kind)
        row.category_id = category_id
        row.date, row.amount_cents = data.date, data.amount_cents
        row.settled, row.fixed, row.description = data.settled, data.fixed, data.description
        row.version += 1


def set_settled(db: Database, ref: Ref, settled: bool) -> None:
    with db.write(ref.epoch) as session:
        current = session.get(Entry, ref.id)
        if current and current.version == ref.version + 1 and current.settled == settled:
            return  # the same click, arriving twice
        row = locate(session, Entry, ref)
        if settled:
            _check_not_future(row.date)
            opening = session.get(CashOpening, 1)
            if opening and row.date < opening.date:
                raise ValidationError(
                    f"Este lançamento é anterior ao saldo inicial ({format_date(opening.date)}) e não mudaria o caixa. "
                    "Use Editar: informe o dia do pagamento, ou mantenha a data se já estava pago antes desse saldo."
                )
        row.settled = settled
        row.version += 1


def delete_entry(db: Database, ref: Ref) -> None:
    with db.write(ref.epoch) as session:
        if session.get(Entry, ref.id) is not None:
            session.delete(locate(session, Entry, ref))


def list_entries(db: Database, filters: EntryFilter | None = None) -> list[EntryView]:
    with db.read() as session:
        epoch, now = session.get_one(Meta, 1).epoch, today()
        query = (
            select(Entry, Category)
            .join(Category)
            .where(*(filters or EntryFilter()).clauses())
            .order_by(Entry.date.desc(), Entry.id.desc())
        )
        return [
            EntryView(
                ref=Ref(epoch, row.id, row.version),
                kind=Kind(category.kind),
                category_id=category.id,
                category=category.name,
                date=row.date,
                amount_cents=row.amount_cents,
                # Paid rows dated ahead can only come from older versions: they have not happened yet.
                settled=row.settled and row.date <= now,
                fixed=row.fixed,
                description=row.description,
            )
            for row, category in session.execute(query)
        ]
