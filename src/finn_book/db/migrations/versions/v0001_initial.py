"""Initial schema with default categories.

A frozen snapshot: never import the models here, they will move on.
Batch rebuilds in later revisions must pass `copy_from` so CHECK constraints survive.
"""

import unicodedata
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

MAX_CENTS = 99_999_999_999_999
MAX_PRICE = 1_000_000_000_000
DEFAULTS = {
    "income": ["Salário", "Investimentos", "Comissão"],
    "expense": ["Alimentação", "Aluguel", "Gasolina", "Saúde", "Lazer"],
}


def _int(table: str, column: str, low: int, high: int) -> sa.CheckConstraint:
    rule = f"typeof({column}) = 'integer' AND {column} BETWEEN {low} AND {high}"
    return sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{column}"))


def _check(table: str, name: str, rule: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{name}"))


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete="RESTRICT"
    )


def _pk(table: str, *columns: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(*columns, name=op.f(f"pk_{table}"))


def _unique(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


def upgrade() -> None:
    op.execute("PRAGMA application_id = 1179209294")
    meta = op.create_table(
        "meta",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("epoch", sa.String(32), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        _check("meta", "singleton", "id = 1"),
        _pk("meta", "id"),
    )
    category = op.create_table(
        "category",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(7), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("name_key", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        _check("category", "kind", "kind IN ('income', 'expense')"),
        _pk("category", "id"),
        _unique("category", "kind", "name_key"),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "entry",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("category_id", sa.Integer, nullable=False),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("settled", sa.Boolean, nullable=False),
        sa.Column("fixed", sa.Boolean, nullable=False),
        sa.Column("description", sa.String(200), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        _int("entry", "amount_cents", 1, MAX_CENTS),
        _check("entry", "date", "date(date) IS date"),
        _check("entry", "settled", "settled IN (0, 1)"),
        _check("entry", "fixed", "fixed IN (0, 1)"),
        _fk("entry", "category_id", "category"),
        _pk("entry", "id"),
        _unique("entry", "request_id"),
        sqlite_autoincrement=True,
    )
    op.create_index(op.f("ix_entry_date"), "entry", ["date"])
    op.create_index(op.f("ix_entry_category_id"), "entry", ["category_id"])
    asset = op.create_table(
        "asset",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("ticker", sa.String(12), nullable=False),
        sa.Column("kind", sa.String(5), nullable=False),
        sa.Column("sector", sa.String(60), nullable=True),
        _check("asset", "kind", "kind IN ('stock', 'index')"),
        _pk("asset", "id"),
        _unique("asset", "ticker"),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "trade",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("asset_id", sa.Integer, nullable=False),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("price_e6", sa.Integer, nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        _int("trade", "quantity", 1, 10_000_000_000),
        _int("trade", "price_e6", 1, MAX_PRICE),
        _check("trade", "date", "date(date) IS date"),
        _check("trade", "side", "side IN ('buy', 'sell')"),
        _fk("trade", "asset_id", "asset"),
        _pk("trade", "id"),
        _unique("trade", "request_id"),
        sqlite_autoincrement=True,
    )
    op.create_index(op.f("ix_trade_asset_id_date"), "trade", ["asset_id", "date"])
    op.create_table(
        "split",
        sa.Column("asset_id", sa.Integer, nullable=False),
        sa.Column("ex_date", sa.Date, nullable=False),
        sa.Column("numerator", sa.Integer, nullable=False),
        sa.Column("denominator", sa.Integer, nullable=False),
        sa.Column("cash_in_lieu_cents", sa.Integer, nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        _int("split", "numerator", 1, 100_000),
        _int("split", "denominator", 1, 100_000),
        _int("split", "cash_in_lieu_cents", 0, MAX_CENTS),
        _check("split", "ex_date", "date(ex_date) IS ex_date"),
        _check("split", "source", "source IN ('manual', 'yahoo')"),
        _fk("split", "asset_id", "asset"),
        _pk("split", "asset_id", "ex_date"),
    )
    op.create_table(
        "price",
        sa.Column("asset_id", sa.Integer, nullable=False),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("close_e6", sa.Integer, nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        _int("price", "close_e6", 1, MAX_PRICE * 10),
        _check("price", "date", "date(date) IS date"),
        _check("price", "source", "source IN ('manual', 'yahoo', 'demo')"),
        _fk("price", "asset_id", "asset"),
        _pk("price", "asset_id", "date"),
    )
    op.bulk_insert(meta, [{"id": 1, "epoch": uuid.uuid4().hex, "revision": 0}])
    op.bulk_insert(
        category,
        [
            {"kind": kind, "name": name, "name_key": unicodedata.normalize("NFC", name).casefold(), "version": 1}
            for kind, names in DEFAULTS.items()
            for name in names
        ],
    )
    op.bulk_insert(asset, [{"ticker": "IBOV", "kind": "index", "sector": None}])


def downgrade() -> None:
    raise NotImplementedError("Restore the backup taken before the upgrade instead.")
