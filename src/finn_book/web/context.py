from dataclasses import dataclass

from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.market.base import QuoteProvider


@dataclass(frozen=True)
class Context:
    settings: Settings
    db: Database
    provider: QuoteProvider | None = None
