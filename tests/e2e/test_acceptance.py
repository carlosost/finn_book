"""V4: the test that 1.0.0 failed. A session's work must survive losing the database."""

import os
import re
import shlex
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import closing
from datetime import date, timedelta

import pytest

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.e2e


def command(data, *args):
    return [sys.executable, "-m", "finn_book", "--data-dir", str(data), *args]


def environment():
    return {key: value for key, value in os.environ.items() if not key.startswith("FINN_")}


class Server:
    def __init__(self, data):
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.process = subprocess.Popen(
            command(data, "serve", "--port", str(port)),
            env=environment(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"{self.url}/healthz", timeout=1):  # noqa: S310
                    return
            except OSError:
                time.sleep(0.1)
        self.process.kill()
        raise AssertionError("server did not start")

    def send(self, sig=signal.SIGTERM):
        self.process.send_signal(sig)
        self.process.wait(timeout=30)

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)


@pytest.fixture
def serve():
    servers = []

    def launch(data):
        servers.append(Server(data))
        return servers[-1]

    yield launch
    for server in servers:
        server.kill()


def lose_and_recover(data):
    """Lose the database, then do only what the app prints."""
    (data / "finn_book.db").unlink()
    refused = subprocess.run(command(data, "serve"), env=environment(), capture_output=True, text=True, timeout=30)
    assert refused.returncode == 1
    printed = re.search(r"Para restaurar[^:]*: (.+)", refused.stderr)
    assert printed, refused.stderr
    subprocess.run(shlex.split(printed[1]), env=environment(), check=True, capture_output=True, timeout=30)


def count(path, table):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def brl(cents):
    return f"{cents // 100:,}".replace(",", ".") + f",{cents % 100:02d}"


def settle(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(700)


def test_v4_a_months_session_survives_losing_the_database(serve, tmp_path):
    # A space in the path, like ~/Library/Application Support.
    data = tmp_path / "Application Support" / "MyBudget"
    server = serve(data)
    ago = lambda days: (date.today() - timedelta(days=days)).isoformat()  # noqa: E731, DTZ011
    with playwright.sync_playwright() as runner:
        browser = runner.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(15_000)
        page.goto(f"{server.url}/configuracoes")
        expect(page.locator("#opening-amount")).to_be_visible()
        settle(page)
        page.locator("#opening-amount").fill("12.345,67")
        page.locator("#opening-date").fill(ago(30))
        page.locator("#opening-save").click()
        expect(page.locator("#notices")).to_contain_text("salvo")
        settle(page)

        page.goto(f"{server.url}/lancamentos")
        expect(page.locator("#entries-grid")).to_be_visible()
        settle(page)
        month = [
            ("income", "8.500,00", 28),
            ("expense", "2.200,00", 26),
            ("expense", "432,19", 20),
            ("income", "15,37", 9),
            ("expense", "4,90", 8),
        ]
        for kind, amount, days in month:
            page.locator(f"#new-{kind}").click()
            expect(page.locator("#entry-modal")).to_be_visible()
            expect(page.locator("#entry-date")).not_to_have_value("")
            settle(page)
            page.locator("#entry-amount").fill(amount)
            page.locator("#entry-date").fill(ago(days))
            page.locator("#entry-amount").press("Enter")
            expect(page.locator("#entry-modal")).to_have_count(0)
            settle(page)

        page.goto(f"{server.url}/investimentos")
        expect(page.locator("#tab-trading")).to_be_visible()
        settle(page)
        page.locator("#tab-trading").click()
        page.locator("#trade-new").click()
        expect(page.locator("#trade-date")).not_to_have_value("")
        settle(page)
        for field, value in (("ticker", "PETR4F"), ("quantity", "37"), ("price", "31,47"), ("date", ago(7))):
            page.locator(f"#trade-{field}").fill(value)
        page.locator("#trade-price").press("Enter")
        expect(page.locator("#trade-grid")).to_contain_text("PETR4")
        settle(page)

        server.send()  # straight away: no time for the periodic backup
        lose_and_recover(data)

        database = data / "finn_book.db"
        assert (count(database, "entry"), count(database, "trade"), count(database, "cash_opening")) == (5, 1, 1)
        cash = 1_234_567 + 850_000 - 220_000 - 43_219 + 1_537 - 490 - 37 * 3147
        again = serve(data)
        page.goto(again.url)
        tiles = page.locator("#dash-position .tile")
        expect(tiles.filter(has_text="Saldo em caixa")).to_contain_text(brl(cash))
        expect(tiles.filter(has_text="Caixa + carteira")).to_contain_text(brl(cash + 37 * 3147))
        settle(page)
        browser.close()


def add_category(data):
    with closing(sqlite3.connect(data / "finn_book.db")) as conn:
        conn.execute("INSERT INTO category (kind, name, name_key, version) VALUES ('income', 'Canario', 'canario', 1)")
        conn.execute("UPDATE meta SET revision = revision + 1")
        conn.commit()


def has_category(data):
    with closing(sqlite3.connect(data / "finn_book.db")) as conn:
        return conn.execute("SELECT count(*) FROM category WHERE name = 'Canario'").fetchone()[0] == 1


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP], ids=["stop", "ctrl-c", "terminal"])
def test_v4_every_way_of_stopping_backs_up(serve, tmp_path, sig):
    data = tmp_path / "data"
    server = serve(data)
    time.sleep(1.5)
    add_category(data)
    server.send(sig)
    lose_and_recover(data)
    assert has_category(data)


def test_v4_a_crash_loses_at_most_a_minute(serve, tmp_path):
    data = tmp_path / "data"
    server = serve(data)
    time.sleep(1.5)
    before = set((data / "backups").glob("*.db"))
    add_category(data)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and set((data / "backups").glob("*.db")) == before:
        time.sleep(1)
    server.process.send_signal(signal.SIGKILL)
    server.process.wait(timeout=10)
    lose_and_recover(data)
    assert has_category(data)


def test_v4_failed_backup_is_shown_in_the_app(serve, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "backups").write_text("a file where the folder should be")
    server = serve(data)
    with playwright.sync_playwright() as runner:
        browser = runner.chromium.launch()
        page = browser.new_page()
        page.goto(server.url)
        expect(page.locator("#backup-alert")).to_contain_text("backup", timeout=15_000)
        browser.close()
