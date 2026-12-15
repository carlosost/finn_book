"""The reference totals promised in the plan, also derived independently from the original CSVs."""

from datetime import date

import pytest

from finn_book.domain.dates import Period
from finn_book.domain.errors import ConflictError
from finn_book.domain.money import to_price_e6
from finn_book.services import assets, categories, demo, entries, portfolio, reports, trades


@pytest.fixture
def seeded(db):
    demo.load_demo(db)
    return db


def test_c1_all_rows_and_true_balance(seeded):
    assert len(entries.list_entries(seeded)) == 131
    total = reports.overall_totals(seeded)
    assert (total.income, total.expense, total.projected) == (14_120_700, 12_173_700, 1_947_000)


def test_c2_the_three_hidden_rows_survive_a_save(seeded):
    category = categories.list_categories(seeded, categories.Kind.EXPENSE)[0]
    data = entries.EntryInput(category.id, date(2026, 1, 1), 100, True, False)
    entries.create_entry(seeded, seeded.state().epoch, "8f14e45f-ceea-467f-a0e6-b1b1b1b1b1b1", data)
    found = {(e.date.isoformat(), e.category, e.amount_cents) for e in entries.list_entries(seeded)}
    assert len(entries.list_entries(seeded)) == 132
    assert ("2022-12-10", "Aluguel", 220_000) in found
    assert ("2022-12-10", "Alimentação", 10_000) in found
    assert ("2022-01-10", "Mercado", 80_000) in found


def test_h3_balance_counts_only_paid(seeded):
    assert reports.overall_totals(seeded).balance == 4_147_000


@pytest.mark.parametrize(
    ("start", "end", "income"),
    [(date(2022, 3, 29), date(2022, 3, 31), 475_000), (date(2022, 10, 10), date(2022, 10, 31), 1_000_000)],
)
def test_h2_date_filter_is_inclusive_and_chronological(seeded, start, end, income):
    report = reports.build_report(seeded, entries.EntryFilter(period=Period(start, end)))
    assert report.selected.income == income


def test_h4_accumulated_respects_filter(seeded):
    wanted = [c.id for c in categories.list_categories(seeded) if c.name == "Investimentos"]
    report = reports.build_report(seeded, entries.EntryFilter(category_ids=tuple(wanted)))
    assert report.accumulated[-1][1:] == (11_854_700, 0, 11_854_700)


def test_categories_used_by_entries_are_listed(seeded):
    names = {c.name for c in categories.list_categories(seeded, categories.Kind.EXPENSE)}
    assert {"Alimentação", "Lazer", "Petshop", "Mercado", "Transporte"} <= names


def test_portfolio_reference_numbers(seeded):
    result = portfolio.build_portfolio(seeded)
    assert {p.ticker: p.quantity for p in result.positions} == {"WEGE3": 200, "MGLU3": 200, "TTEN3": 400}
    assert (round(result.value), round(result.realized), round(result.unrealized)) == (1_318_000, 62_900, 328_400)
    assert result.as_of == date(2023, 6, 23)


@pytest.mark.parametrize("period", list(portfolio.PERIODS))
def test_h12_stale_history_works_for_every_period(seeded, period):
    result = portfolio.build_portfolio(seeded, period)
    assert result.returns and result.benchmark
    assert len(result.positions) == 3


def test_h13_seed_has_one_price_basis(seeded):
    result = portfolio.build_portfolio(seeded)
    for ticker, series in result.asset_returns.items():
        levels = [1 + pct / 100 for _, pct in series]
        assert all(0.6 < b / a < 1.6 for a, b in zip(levels, levels[1:], strict=False)), ticker


def test_h14_index_uses_published_weights():
    weights = {w.ticker: w.percent for w in assets.index_weights()}
    assert len(weights) == 88
    assert sum(weights.values()) == pytest.approx(100)
    assert (weights["VALE3"], weights["EMBR3"]) == (15.43, 0.620)


def test_h17_sectors_by_market_value_and_not_split_by_spelling(seeded):
    result = portfolio.build_portfolio(seeded)
    expected = {}
    for p in result.open_positions:
        expected[p.sector] = expected.get(p.sector, 0) + float(p.value / result.value) * 100
    for sector, mine, _ in result.sectors:
        assert mine == pytest.approx(expected.get(sector, 0))
    names = [row[0] for row in result.sectors]
    assert "Financ e Outros" not in names and "Cons N Ciclico" not in names
    assert sum(row[2] for row in result.sectors_held) == pytest.approx(100)


def test_demo_refuses_non_empty(seeded):
    with pytest.raises(ConflictError):
        demo.load_demo(seeded)
    assert len(entries.list_entries(seeded)) == 131


def test_h10_adding_a_trade_to_the_existing_book(seeded):
    data = trades.TradeInput("wege3", date(2026, 12, 14), trades.Side.BUY, 1, to_price_e6(50))
    trades.create_trade(seeded, seeded.state().epoch, "0b7e6f3a-2d7c-4b3e-9a57-6a3f1d2c4b5e", data)
    assert len(trades.list_trades(seeded)) == 6
