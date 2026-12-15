"""Tables. A change here needs a migration; a test compares both."""

import datetime as dt

from sqlalchemy import CheckConstraint, ForeignKey, Index, MetaData, String, UniqueConstraint, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from finn_book.domain.money import MAX_CENTS, MAX_PRICE_E6, MAX_QUANTITY

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _integer(column: str, low: int, high: int) -> CheckConstraint:
    # SQLite would happily store 1.5 in an INTEGER column.
    return CheckConstraint(f"typeof({column}) = 'integer' AND {column} BETWEEN {low} AND {high}", name=column)


def _iso_date(column: str) -> CheckConstraint:
    return CheckConstraint(f"date({column}) IS {column}", name=column)


class Meta(Base):
    __tablename__ = "meta"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    epoch: Mapped[str] = mapped_column(String(32))
    revision: Mapped[int]


class Category(Base):
    __tablename__ = "category"
    __table_args__ = (
        CheckConstraint("kind IN ('income', 'expense')", name="kind"),
        UniqueConstraint("kind", "name_key"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(7))
    name: Mapped[str] = mapped_column(String(60))
    name_key: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(default=1)


class Entry(Base):
    __tablename__ = "entry"
    __table_args__ = (
        _integer("amount_cents", 1, MAX_CENTS),
        _iso_date("date"),
        CheckConstraint("settled IN (0, 1)", name="settled"),
        CheckConstraint("fixed IN (0, 1)", name="fixed"),
        Index(None, "date"),
        Index(None, "category_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id", ondelete="RESTRICT"))
    date: Mapped[dt.date]
    amount_cents: Mapped[int]
    settled: Mapped[bool]
    fixed: Mapped[bool]
    description: Mapped[str] = mapped_column(String(200))
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    version: Mapped[int] = mapped_column(default=1)

    category: Mapped[Category] = relationship()


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (CheckConstraint("kind IN ('stock', 'index')", name="kind"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), unique=True)
    kind: Mapped[str] = mapped_column(String(5))
    sector: Mapped[str | None] = mapped_column(String(60))


class TradeRow(Base):
    __tablename__ = "trade"
    __table_args__ = (
        _integer("quantity", 1, MAX_QUANTITY),
        _integer("price_e6", 1, MAX_PRICE_E6),
        _iso_date("date"),
        CheckConstraint("side IN ('buy', 'sell')", name="side"),
        CheckConstraint("from_cash IN (0, 1)", name="from_cash"),
        Index(None, "asset_id", "date"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="RESTRICT"))
    date: Mapped[dt.date]
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int]
    price_e6: Mapped[int]
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    version: Mapped[int] = mapped_column(default=1)
    from_cash: Mapped[bool] = mapped_column(server_default=false())

    asset: Mapped[Asset] = relationship()


class SplitRow(Base):
    __tablename__ = "split"
    __table_args__ = (
        _integer("numerator", 1, 100_000),
        _integer("denominator", 1, 100_000),
        _integer("cash_in_lieu_cents", 0, MAX_CENTS),
        _iso_date("ex_date"),
        CheckConstraint("source IN ('manual', 'yahoo')", name="source"),
        _iso_date("cash_paid_on"),
    )

    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="RESTRICT"), primary_key=True)
    ex_date: Mapped[dt.date] = mapped_column(primary_key=True)
    numerator: Mapped[int]
    denominator: Mapped[int]
    cash_in_lieu_cents: Mapped[int] = mapped_column(default=0)
    source: Mapped[str] = mapped_column(String(10))
    # When the money for fractions arrived; empty means it does not move cash.
    cash_paid_on: Mapped[dt.date | None]


class PriceRow(Base):
    __tablename__ = "price"
    __table_args__ = (
        # Index levels exceed any share price, so the bound is wider than for trades.
        _integer("close_e6", 1, MAX_PRICE_E6 * 10),
        _iso_date("date"),
        CheckConstraint("source IN ('manual', 'yahoo', 'demo')", name="source"),
    )

    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="RESTRICT"), primary_key=True)
    date: Mapped[dt.date] = mapped_column(primary_key=True)
    close_e6: Mapped[int]
    source: Mapped[str] = mapped_column(String(10))


class CashOpening(Base):
    """What was in cash at the start of `date`. At most one row."""

    __tablename__ = "cash_opening"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        _integer("amount_cents", -MAX_CENTS, MAX_CENTS),
        _iso_date("date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date]
    amount_cents: Mapped[int]
