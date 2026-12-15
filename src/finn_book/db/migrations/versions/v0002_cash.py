"""Trades can move cash, and cash can have an opening balance."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

MAX_CENTS = 99_999_999_999_999


def upgrade() -> None:
    # Plain SQL: a batch rebuild would need every CHECK of `trade` repeated. The default is off so
    # trades recorded before this version keep the balance the user already saw.
    op.execute(
        "ALTER TABLE trade ADD COLUMN from_cash BOOLEAN DEFAULT 0 NOT NULL "
        "CONSTRAINT ck_trade_from_cash CHECK (from_cash IN (0, 1))"
    )
    # Empty for existing events, for the same reason: their cash may already be recorded as income.
    op.execute(
        "ALTER TABLE split ADD COLUMN cash_paid_on DATE "
        "CONSTRAINT ck_split_cash_paid_on CHECK (date(cash_paid_on) IS cash_paid_on)"
    )
    op.create_table(
        "cash_opening",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_cash_opening_singleton")),
        sa.CheckConstraint(
            f"typeof(amount_cents) = 'integer' AND amount_cents BETWEEN {-MAX_CENTS} AND {MAX_CENTS}",
            name=op.f("ck_cash_opening_amount_cents"),
        ),
        sa.CheckConstraint("date(date) IS date", name=op.f("ck_cash_opening_date")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cash_opening")),
    )


def downgrade() -> None:
    raise NotImplementedError("Restore the backup taken before the upgrade instead.")
