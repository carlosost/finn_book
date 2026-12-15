"""Audit part B: what a good public 1.0 needed (B9..B17). B9 and B10 are in the browser tests."""

import re
import subprocess
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from webkit import Client

from finn_book import __main__ as cli
from finn_book.config import Settings
from finn_book.domain.errors import ValidationError
from finn_book.domain.positions import Side
from finn_book.services import assets, categories, entries, prices, reports, trades
from finn_book.web.app import create_app
from finn_book.web.context import Context
from finn_book.web.pages.investments import market

ROOT = Path(__file__).resolve().parents[2]
DAY = date(2026, 3, 10)


def buy(db, ticker="PETR4", day=DAY):
    data = trades.TradeInput(ticker, day, Side.BUY, 5, 10_000_000)
    trades.create_trade(db, db.state().epoch, str(uuid.uuid4()), data)


@pytest.mark.parametrize(("typed", "stored"), [("PETR4F", "PETR4"), ("sanb11f", "SANB11"), ("PETR4F.SA", "PETR4")])
def test_b11_fractional_market_ticker_is_the_same_asset(db, typed, stored):
    assert assets.normalize_ticker(typed) == stored
    buy(db, typed)
    buy(db, stored)
    assert [a.ticker for a in assets.list_assets(db) if not a.is_index] == [stored]


@pytest.mark.parametrize("typed", ["PETRF", "F", "IBOVF", "PETR4FF"])
def test_b11_still_rejects_nonsense(typed):
    with pytest.raises(ValidationError):
        assets.normalize_ticker(typed)


def test_b12_price_filter_learns_about_new_assets(db):
    client = Client(create_app(Settings(data_dir=db.path.parent), db))
    buy(db)
    updates = client.updates(client.fire("changed.data", "price-filter.options", {"changed.data": db.state().token}))
    assert "PETR4" in str(updates["price-filter.options"])


def test_b12_every_price_of_one_asset_is_reachable(db, epoch):
    buy(db, day=date(2014, 1, 2))
    asset = next(a.id for a in assets.list_assets(db) if a.ticker == "PETR4")
    first = date(2014, 1, 3)
    from finn_book.db.models import PriceRow

    with db.write(epoch) as session:
        session.add_all(
            PriceRow(asset_id=asset, date=first + timedelta(days=n), close_e6=10_000_000, source="manual")
            for n in range(2500)
        )
    assert min(p.date for p in prices.list_prices(db, asset)) == first
    assert len(prices.list_prices(db, None)) == prices.RECENT_LIMIT


def test_b13_empty_months_are_shown(db, epoch):
    category = categories.list_categories(db)[0].id
    for day in (date(2025, 11, 5), date(2026, 3, 5)):
        data = entries.EntryInput(category, day, 100, True, False)
        entries.create_entry(db, epoch, str(uuid.uuid4()), data)
    months = reports.build_report(db, entries.EntryFilter()).months
    assert [m.month for m, _, _ in months] == [11, 12, 1, 2, 3]
    assert months[1][1:] == (0, 0)


def test_b13_accents_do_not_change_the_order(db, epoch):
    categories.add_category(db, epoch, categories.Kind.EXPENSE, "Água")
    names = [c.name for c in categories.list_categories(db, categories.Kind.EXPENSE)]
    assert names == ["Água", "Alimentação", "Aluguel", "Gasolina", "Lazer", "Saúde"]


def test_b14_quotes_hint_matches_how_the_app_runs(db):
    for howto in ("make serve-quotes", "make docker-up QUOTES=1"):
        settings = Settings(data_dir=db.path.parent, quotes_howto=howto)
        assert howto in str(market.layout(Context(settings, db)))


def test_b14_quotes_can_be_enabled_by_environment(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli, "serve", lambda settings, quotes: seen.update(quotes=quotes))
    monkeypatch.setenv("FINN_QUOTES", "1")
    cli.main(["--data-dir", str(tmp_path), "serve"])
    assert seen == {"quotes": True}


def test_b14_image_is_on_supported_debian():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "trixie" in dockerfile and "bookworm" not in dockerfile


def test_b15_scheduled_scan_and_grouped_fixes():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "schedule:" in workflow and "make image-scan" in workflow
    for action in re.findall(r"uses: \S+@(\S+)", workflow):
        assert re.fullmatch(r"[0-9a-f]{40}", action), "actions are pinned by commit"
    assert "applies-to: security-updates" in (ROOT / ".github/dependabot.yml").read_text()


def test_b16_public_docs():
    assert "git clone https://github.com/carlosost/finn_book" in (ROOT / "README.md").read_text()
    assert "git switch -c" in (ROOT / "CONTRIBUTING.md").read_text()
    assert (ROOT / "SECURITY.md").is_file()
    assert "## 1.0.0" in (ROOT / "CHANGELOG.md").read_text()


def test_b17_demo_prices_are_exactly_what_the_generator_makes():
    made = subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_demo_prices.py"), "--stdout"], capture_output=True, check=True
    ).stdout.decode()
    assert made == (ROOT / "src/finn_book/demo/prices.csv").read_text()
