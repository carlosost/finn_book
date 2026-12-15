import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from finn_book.db.models import Category, Entry, TradeRow
from finn_book.domain.errors import ConflictError, NotFoundError, ValidationError

Versioned = TypeVar("Versioned", Category, Entry, TradeRow)


@dataclass(frozen=True)
class Ref:
    """Identifies exactly what the user was looking at."""

    epoch: str
    id: int
    version: int

    @classmethod
    def from_data(cls, data: Any) -> "Ref":
        try:
            return cls(str(data["epoch"]), int(data["id"]), int(data["version"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ValidationError("Selecione um registro.") from error


def locate[Versioned: (Category, Entry, TradeRow)](session: Session, model: type[Versioned], ref: Ref) -> Versioned:
    row = session.get(model, ref.id)
    if row is None:
        raise NotFoundError("Este registro já foi excluído. Atualize a tela.")
    if row.version != ref.version:
        raise ConflictError("Este registro mudou em outra tela. Reabra-o antes de salvar para não perder a alteração.")
    return row


def clean_text(value: str | None, limit: int, label: str) -> str:
    text = unicodedata.normalize("NFC", " ".join((value or "").split()))
    if len(text) > limit:
        raise ValidationError(f"O campo {label} aceita até {limit} caracteres.")
    if any(unicodedata.category(char) == "Cc" for char in text):
        raise ValidationError(f"O campo {label} tem caracteres inválidos.")
    return text


def check_request_id(value: str | None) -> str:
    try:
        return str(uuid.UUID(value or ""))
    except ValueError as error:
        raise ValidationError("Formulário expirado. Feche e abra novamente.") from error
