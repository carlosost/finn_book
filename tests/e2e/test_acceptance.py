"""V4: the test that 1.0.0 failed. A session's work must survive losing the database."""

import contextlib
import os
import re
import select
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]
# Becomes the session leader of the terminal on fd 0, then the command, like a terminal profile or `ssh -t`.
AS_SESSION_LEADER = "import os, sys; os.login_tty(0); exec(sys.argv[1]); os.execvp(sys.argv[2], sys.argv[2:])"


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


def test_v4_a_months_session_survives_losing_the_database(serve, browser, tmp_path):
    # A space in the path, like ~/Library/Application Support.
    data = tmp_path / "Application Support" / "MyBudget"
    server = serve(data)
    ago = lambda days: (date.today() - timedelta(days=days)).isoformat()  # noqa: E731, DTZ011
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
    page.close()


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


def test_v4_failed_backup_is_shown_in_the_app(serve, browser, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "backups").write_text("a file where the folder should be")
    server = serve(data)
    page = browser.new_page()
    page.goto(server.url)
    expect(page.locator("#backup-alert")).to_contain_text("backup", timeout=15_000)
    page.close()


def make_serve(port):
    return ["make", "-C", str(ROOT), "serve", f"PORT={port}"]


class Terminal:
    """A command as the session leader of its own terminal, with no shell above it to pass a hangup on."""

    def __init__(self, data, prepare="", argv=make_serve):
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.port = port
        self.url = f"http://127.0.0.1:{port}/healthz"
        env = environment()
        for name in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL"):  # the tests themselves may run under make
            env.pop(name, None)
        env["FINN_DATA_DIR"] = str(data)
        self.group_file = data.parent / "group"  # written by commands that start make in a group of its own
        self.master, terminal = os.openpty()
        self.process = subprocess.Popen(
            [sys.executable, "-c", AS_SESSION_LEADER, prepare, *argv(port)],
            cwd=data.parent,  # nohup writes nohup.out where it starts
            env=env,
            stdin=terminal,
            stdout=terminal,
            stderr=terminal,
        )
        os.close(terminal)

    def serving(self):
        try:
            with urllib.request.urlopen(self.url, timeout=1):  # noqa: S310
                return True
        except OSError:
            return False

    def read_output(self):
        while select.select([self.master], [], [], 0)[0]:
            try:
                if not os.read(self.master, 65536):
                    return
            except OSError:
                return

    def wait_until_serving(self):
        for _ in range(150):
            self.read_output()
            if self.serving():
                return
            time.sleep(0.1)
        raise AssertionError("server did not start")

    def hang_up(self):
        if self.master is not None:
            os.close(self.master)
            self.master = None

    def clean_up(self):
        # The group outlives make when the bug is present, so signal the group and not only make.
        serving = self.serving()
        groups = [self.process.pid] if serving or self.process.poll() is None else []
        if serving and self.group_file.exists():
            groups.append(int(self.group_file.read_text()))
        for group in groups:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGKILL)
        self.hang_up()
        self.process.wait(timeout=10)


@pytest.fixture
def terminal():
    opened = []

    def launch(data, prepare="", argv=make_serve, wait=True):
        opened.append(Terminal(data, prepare, argv))
        if wait:
            opened[-1].wait_until_serving()
        return opened[-1]

    yield launch
    for each in opened:
        each.clean_up()


@pytest.mark.parametrize(
    "prepare",
    [
        "",
        "os.dup2(os.open(os.devnull, os.O_RDONLY), 0)",
        "n = os.open(os.devnull, os.O_WRONLY); os.dup2(n, 1); os.dup2(n, 2)",
        # fd 9 holds the terminal: with no descriptor on it at all macOS hangs up nobody, so there is nothing to test.
        "os.dup2(0, 9); n = os.open(os.devnull, os.O_RDWR); [os.dup2(n, fd) for fd in (0, 1, 2)]",
        "n = os.open('/dev/tty', os.O_WRONLY); os.dup2(n, 1); os.dup2(n, 2)",
    ],
    ids=["all-tty", "stdin-redirected", "output-redirected", "all-redirected", "output-dev-tty"],
)
def test_v5_closing_the_terminal_of_make_stops_and_backs_up(terminal, tmp_path, prepare):
    data = tmp_path / "data"
    running = terminal(data, prepare)
    os.write(running.master, b"typed ahead\n")
    time.sleep(1.5)
    running.read_output()
    assert running.serving(), "stopped while the terminal was still open"
    add_category(data)
    running.hang_up()
    # Far below the 30 s of the periodic backup, which would hide a server that never stopped.
    try:
        running.process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pytest.fail("still running 10 s after the terminal closed")
    assert not running.serving()
    lose_and_recover(data)
    assert has_category(data)


def test_v5_a_hangup_sent_only_to_make_stops_and_backs_up(terminal, tmp_path):
    data = tmp_path / "data"
    running = terminal(data)
    time.sleep(1.5)
    add_category(data)
    running.process.send_signal(signal.SIGHUP)  # the terminal itself stays open
    deadline = time.monotonic() + 10
    while running.process.poll() is None and time.monotonic() < deadline:
        running.read_output()
        time.sleep(0.1)
    assert running.process.poll() is not None, "still running 10 s after make was hung up"
    lose_and_recover(data)
    assert has_category(data)


@pytest.mark.parametrize("delay", [0.1, 0.2, 0.4, 0.7])
def test_v5_closing_the_terminal_during_start_up_stops_it(terminal, tmp_path, delay):
    running = terminal(tmp_path / "data", wait=False)
    time.sleep(delay)
    running.hang_up()
    try:
        running.process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pytest.fail("still running 10 s after a hangup during start-up")
    time.sleep(1)
    assert not running.serving()


# A session leader that puts make in a session of its own and takes a second to leave after a hangup.
SETSID = """
import signal, subprocess, sys, time
child = subprocess.Popen(sys.argv[2:], start_new_session=True)
open(sys.argv[1], "w").write(str(child.pid))
signal.signal(signal.SIGHUP, lambda *_: (time.sleep(1), sys.exit()))
while True:
    time.sleep(0.1)
"""
DISOWN = """
set -m
group=$1; shift
"$@" &
echo $! > "$group"
disown
trap 'sleep 1' EXIT
trap 'exit' HUP
while :; do sleep 0.2; done
"""


@pytest.mark.parametrize(
    "how", ["nohup-make", "nohup-make-redirected", "trap-make", "setsid-make", "disown-make", "make-start", "python"]
)
def test_v5_deliberate_background_survives_a_closed_terminal(terminal, tmp_path, how):
    # The real commands: make 3.81 resets an ignored SIGHUP in its child, so ignoring it here would prove nothing.
    group = str(tmp_path / "group")
    prepare, argv = {
        "nohup-make": ("", lambda port: ["nohup", *make_serve(port)]),
        "nohup-make-redirected": (
            "n = os.open(os.devnull, os.O_WRONLY); os.dup2(n, 1); os.dup2(n, 2)",
            lambda port: ["nohup", *make_serve(port)],
        ),
        "trap-make": ("", lambda port: ["sh", "-c", "trap '' HUP; exec \"$@\"", "sh", *make_serve(port)]),
        "setsid-make": ("", lambda port: [sys.executable, "-c", SETSID, group, *make_serve(port)]),
        "disown-make": ("", lambda port: ["bash", "-c", DISOWN, "bash", group, *make_serve(port)]),
        "make-start": (
            "",
            lambda port: ["make", "-C", str(ROOT), "start", f"PORT={port}", f"RUN_DIR={tmp_path / 'run'}"],
        ),
        "python": (
            "import signal; signal.signal(signal.SIGHUP, signal.SIG_IGN)",
            lambda port: [sys.executable, "-m", "finn_book", "serve", "--port", str(port)],
        ),
    }[how]
    running = terminal(tmp_path / "data", prepare, argv)
    time.sleep(1.5)
    running.read_output()
    running.hang_up()
    time.sleep(3)
    assert running.serving(), "a deliberate background run must survive a closed terminal"


def test_v5_failed_last_backup_exits_3_even_without_a_terminal(terminal, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "backups").write_text("a file where the folder should be")
    running = terminal(data, argv=lambda port: [sys.executable, "-m", "finn_book", "serve", "--port", str(port)])
    running.hang_up()
    assert running.process.wait(timeout=30) == 3


@pytest.mark.parametrize("ending", ["", " &"], ids=["foreground", "background"])
@pytest.mark.parametrize("shell", [["bash", "--norc", "--noprofile", "-i"], ["zsh", "-f", "-i"]], ids=["bash", "zsh"])
def test_v5_nohup_make_typed_in_a_shell_survives_a_closed_terminal(terminal, tmp_path, shell, ending):
    # With a shell as the session leader the hangup reaches the whole job, Python included.
    if not shutil.which(shell[0]):
        pytest.skip(f"no {shell[0]} here")
    running = terminal(tmp_path / "data", argv=lambda _port: shell, wait=False)
    job = f"echo $$ > {shlex.quote(str(running.group_file))}; exec nohup {shlex.join(make_serve(running.port))}"
    time.sleep(0.7)
    os.write(running.master, f"sh -c {shlex.quote(job)}{ending}\n".encode())
    running.wait_until_serving()
    time.sleep(1.5)
    running.read_output()
    running.hang_up()
    time.sleep(3)
    assert running.serving(), "nohup make serve must survive a closed terminal"


def test_v5_nohup_make_inside_a_script_survives_a_closed_terminal(terminal, tmp_path):
    def script(port):
        return ["sh", "-c", 'nohup "$@"; echo done', "sh", *make_serve(port)]

    running = terminal(tmp_path / "data", argv=script)
    time.sleep(1.5)
    running.read_output()
    running.hang_up()
    time.sleep(3)
    assert running.serving(), "nohup make serve must survive a closed terminal"


def test_v5_a_recipe_that_ignores_hangup_outlives_a_hung_up_make(terminal, tmp_path):
    def own_makefile(port):
        recipe = shlex.join(["nohup", sys.executable, "-m", "finn_book", "serve", "--port", str(port)])
        (tmp_path / "Makefile").write_text(f"serve:\n\t{recipe}\n")
        return ["make", "serve"]

    running = terminal(tmp_path / "data", argv=own_makefile)
    time.sleep(1.5)
    running.read_output()
    running.hang_up()
    time.sleep(3)
    assert running.serving(), "Python was told to ignore hangups"


def test_v5_failed_last_backup_exits_3_with_stderr_closed(terminal, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "backups").write_text("a file where the folder should be")

    def python(port):
        return [sys.executable, "-m", "finn_book", "serve", "--port", str(port)]

    running = terminal(data, "os.close(2)", python)
    running.hang_up()
    assert running.process.wait(timeout=30) == 3
