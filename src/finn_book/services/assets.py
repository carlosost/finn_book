import csv
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources

from sqlalchemy import select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import Asset
from finn_book.domain.errors import ValidationError

# B3 cash market: four characters starting with a letter, one or two digits. The index has no digits.
_TICKER = re.compile(r"([A-Z][A-Z0-9]{3}[0-9]{1,2})F?")
INDEX = "IBOV"
NO_SECTOR = "Fora do IBOV de referência"


@dataclass(frozen=True)
class Weight:
    ticker: str
    sector: str
    percent: float


@dataclass(frozen=True)
class AssetView:
    id: int
    ticker: str
    is_index: bool


@cache
def index_weights() -> tuple[Weight, ...]:
    source = resources.files("finn_book.demo").joinpath("ibov_weights.csv")
    with source.open(encoding="utf-8") as handle:
        return tuple(Weight(r["ticker"], r["sector"], float(r["weight"])) for r in csv.DictReader(handle))


def normalize_ticker(value: str | None) -> str:
    ticker = (value or "").strip().upper().removesuffix(".SA")
    match = _TICKER.fullmatch(ticker)
    if not match:
        raise ValidationError("Ticker inválido. Use o código da B3, como PETR4 ou SANB11.")
    # A trailing F is only the fractional market, as printed on brokerage notes: the same share.
    return match[1]


def get_or_create(session: Session, ticker: str) -> Asset:
    row = session.scalar(select(Asset).where(Asset.ticker == ticker))
    if row is None:
        sector = next((w.sector for w in index_weights() if w.ticker == ticker), None)
        row = Asset(ticker=ticker, kind="stock", sector=sector)
        session.add(row)
        session.flush()
    return row


def list_assets(db: Database) -> list[AssetView]:
    with db.read() as session:
        rows = session.scalars(select(Asset).order_by(Asset.kind.desc(), Asset.ticker))
        return [AssetView(row.id, row.ticker, row.kind == "index") for row in rows]
