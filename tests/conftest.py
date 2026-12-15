import pytest

from finn_book.db.engine import Database


@pytest.fixture
def db(tmp_path):
    return Database.open(tmp_path / "data" / "finn_book.db")


@pytest.fixture
def epoch(db):
    return db.state().epoch
