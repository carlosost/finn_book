import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import Category, Entry, Meta
from finn_book.domain.errors import ConflictError, ValidationError
from finn_book.services.common import Ref, clean_text, locate

NAME_LIMIT = 60


class Kind(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


@dataclass(frozen=True)
class CategoryView:
    ref: Ref
    kind: Kind
    name: str
    uses: int

    @property
    def id(self) -> int:
        return self.ref.id


def _alphabetical(name: str) -> tuple[str, str]:
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if unicodedata.category(c) != "Mn")
    return plain.casefold(), name


def list_categories(db: Database, kind: Kind | None = None) -> list[CategoryView]:
    with db.read() as session:
        epoch = session.get_one(Meta, 1).epoch
        query = select(Category, func.count(Entry.id)).outerjoin(Entry).group_by(Category.id)
        if kind:
            query = query.where(Category.kind == kind.value)
        found = [
            CategoryView(Ref(epoch, row.id, row.version), Kind(row.kind), row.name, uses)
            for row, uses in session.execute(query)
        ]
    # In Python: SQLite sorts by code point, which puts "Água" after "Saúde".
    return sorted(found, key=lambda item: (item.kind is Kind.EXPENSE, _alphabetical(item.name)))


def _name_and_key(name: str | None) -> tuple[str, str]:
    cleaned = clean_text(name, NAME_LIMIT, "nome")
    if not cleaned:
        raise ValidationError("Informe o nome da categoria.")
    return cleaned, cleaned.casefold()


def _check_unique(session: Session, kind: str, key: str, own_id: int | None = None) -> None:
    found = session.scalar(select(Category.id).where(Category.kind == kind, Category.name_key == key))
    if found is not None and found != own_id:
        raise ConflictError("Já existe uma categoria com esse nome.")


def add_category(db: Database, epoch: str, kind: Kind, name: str | None) -> int:
    cleaned, key = _name_and_key(name)
    with db.write(epoch) as session:
        _check_unique(session, kind.value, key)
        row = Category(kind=kind.value, name=cleaned, name_key=key, version=1)
        session.add(row)
        session.flush()
        return row.id


def rename_category(db: Database, ref: Ref, name: str | None) -> None:
    cleaned, key = _name_and_key(name)
    with db.write(ref.epoch) as session:
        row = locate(session, Category, ref)
        _check_unique(session, row.kind, key, row.id)
        row.name, row.name_key = cleaned, key
        row.version += 1


def delete_category(db: Database, ref: Ref) -> None:
    with db.write(ref.epoch) as session:
        if session.get(Category, ref.id) is None:
            return
        row = locate(session, Category, ref)
        uses = session.scalar(select(func.count(Entry.id)).where(Entry.category_id == row.id))
        if uses:
            raise ConflictError(f"A categoria está em uso em {uses} lançamento(s). Mude-os antes de excluir.")
        session.delete(row)
