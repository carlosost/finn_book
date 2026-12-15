from dataclasses import dataclass
from typing import Protocol

from finn_book.config import Settings
from finn_book.db.engine import Database
from finn_book.market.base import QuoteProvider


class BackupHealth(Protocol):
    def problem(self) -> str | None: ...


@dataclass(frozen=True)
class Context:
    settings: Settings
    db: Database
    provider: QuoteProvider | None = None
    backups: BackupHealth | None = None
