import signal
import subprocess
import sys
import time

import pytest

from finn_book import hangup

HUP = f"{1 << (signal.SIGHUP - 1):016x}"
NONE = f"{0:016x}"


@pytest.mark.parametrize(
    ("ignored", "caught", "expected"),
    [(HUP, NONE, (True, False)), (NONE, HUP, (False, True)), (NONE, NONE, (False, False))],
)
def test_v5_linux_status_is_read(ignored, caught, expected):
    found = hangup.from_proc_status(f"Name:\tmake\nPid:\t7\nSigIgn:\t{ignored}\nSigCgt:\t{caught}\n")
    assert found == ("make", *expected)


@pytest.mark.parametrize("text", ["", "Name:\tmake\n", "Name:\tmake\nSigIgn:\tzz\nSigCgt:\t0\n"])
def test_v5_an_unreadable_status_is_unknown(text):
    assert hangup.from_proc_status(text) is None


@pytest.mark.parametrize(
    ("action", "expected"), [("SIG_IGN", (True, False)), ("SIG_DFL", (False, False)), ("handler", (False, True))]
)
def test_v5_this_platform_reports_a_real_process(action, expected):
    chosen = "lambda *_: None" if action == "handler" else f"signal.{action}"
    code = f"import signal, time; signal.signal(signal.SIGHUP, {chosen}); print(1, flush=True); time.sleep(30)"
    with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as child:
        try:
            assert child.stdout.readline()
            time.sleep(0.05)
            found = hangup.look(child.pid)
        finally:
            child.kill()
    assert found is not None
    assert (found.ignores_hangup, found.catches_hangup) == expected


@pytest.mark.parametrize(
    ("parent", "stops"),
    [
        (hangup.Process("make", False, False), True),
        (hangup.Process("make", True, False), False),
        (hangup.Process("make", False, True), False),
        (hangup.Process("zsh", False, False), False),
        (None, False),
    ],
)
def test_v5_only_a_make_that_was_hung_up_stops_the_app(monkeypatch, parent, stops):
    monkeypatch.setattr(hangup, "look", lambda _pid: parent)
    assert hangup.make_was_hung_up() is stops


@pytest.mark.parametrize(
    ("parent", "ignores"),
    [
        (hangup.Process("make", True, False), True),
        (hangup.Process("make", False, True), False),
        (hangup.Process("zsh", True, False), False),
        (None, False),
    ],
)
def test_v5_only_an_ignoring_make_passes_that_on(monkeypatch, parent, ignores):
    monkeypatch.setattr(hangup, "look", lambda _pid: parent)
    assert hangup.make_ignores_hangup() is ignores
