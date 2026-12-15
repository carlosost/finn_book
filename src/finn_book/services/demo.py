"""Optional demo data; refuses to mix with real data."""

import csv
import uuid
from datetime import date
from importlib import resources

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finn_book.db.engine import Database
from finn_book.db.models import Asset, CashOpening, Category, Entry, PriceRow, SplitRow, TradeRow
from finn_book.domain.errors import ConflictError
from finn_book.services.assets import INDEX, get_or_create
from finn_book.services.trades import check_timeline


def _rows(name: str) -> list[dict[str, str]]:
    with resources.files("finn_book.demo").joinpath(name).open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def is_empty(session: Session) -> bool:
    models = (Entry, TradeRow, PriceRow, SplitRow, CashOpening)
    return not any(session.scalar(select(func.count()).select_from(model)) for model in models)


def load_demo(db: Database) -> None:
    with db.write(db.state().epoch) as session:
        if not is_empty(session):
            raise ConflictError("O banco já tem dados. A demonstração só é carregada em um banco vazio.")

        categories = {(c.kind, c.name_key): c for c in session.scalars(select(Category))}
        for item in _rows("categories.csv"):
            key = (item["kind"], item["name"].casefold())
            if key not in categories:
                categories[key] = Category(kind=item["kind"], name=item["name"], name_key=key[1], version=1)
                session.add(categories[key])

        for item in _rows("entries.csv"):
            session.add(
                Entry(
                    category=categories[(item["kind"], item["category"].casefold())],
                    date=date.fromisoformat(item["date"]),
                    amount_cents=int(item["amount_cents"]),
                    settled=item["settled"] == "1",
                    fixed=item["fixed"] == "1",
                    description=item["description"],
                    request_id=str(uuid.uuid4()),
                    version=1,
                )
            )

        assets = {INDEX: session.scalars(select(Asset).where(Asset.ticker == INDEX)).one()}
        for item in _rows("trades.csv"):
            ticker = item["ticker"]
            assets[ticker] = get_or_create(session, ticker)
            session.add(
                TradeRow(
                    asset_id=assets[ticker].id,
                    date=date.fromisoformat(item["date"]),
                    side=item["side"],
                    quantity=int(item["quantity"]),
                    price_e6=int(item["price_e6"]),
                    request_id=str(uuid.uuid4()),
                    version=1,
                    from_cash=True,
                )
            )
        session.add_all(
            PriceRow(
                asset_id=assets[item["ticker"]].id,
                date=date.fromisoformat(item["date"]),
                close_e6=int(item["close_e6"]),
                source="demo",
            )
            for item in _rows("prices.csv")
        )
        for asset in assets.values():
            check_timeline(session, asset.id)
