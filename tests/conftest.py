import pytest

from finn_book.db.engine import Database


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    """No test may ever see, let alone write to, the real data directory."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("FINN_DATA_DIR", str(home / "data"))


@pytest.fixture
def db(tmp_path):
    return Database.open(tmp_path / "data" / "finn_book.db")


@pytest.fixture
def epoch(db):
    return db.state().epoch
