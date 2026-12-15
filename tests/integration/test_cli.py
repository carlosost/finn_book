import pytest

from finn_book import __main__ as cli
from finn_book.config import Settings, default_data_dir
from finn_book.db.engine import Database
from finn_book.db.lock import data_dir_lock
from finn_book.services import entries


def count(path):
    return len(entries.list_entries(Database.open(path / "finn_book.db")))


def test_demo_backup_restore(tmp_path, capsys):
    data = tmp_path / "data"
    where = ["--data-dir", str(data)]
    cli.main([*where, "demo"])
    assert count(data) == 131
    cli.main([*where, "backup", "--to", str(tmp_path / "out")])
    saved = next((tmp_path / "out").iterdir())
    with pytest.raises(SystemExit):
        cli.main([*where, "restore", str(saved)])
    cli.main([*where, "restore", str(saved), "--yes"])
    assert count(data) == 131
    with pytest.raises(SystemExit):
        cli.main([*where, "demo"])
    assert "já tem dados" in capsys.readouterr().err


def test_backup_without_database_creates_nothing(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["--data-dir", str(tmp_path / "none"), "backup"])
    assert not (tmp_path / "none").exists()


def test_writing_commands_respect_the_lock(tmp_path):
    with data_dir_lock(tmp_path), pytest.raises(SystemExit):
        cli.main(["--data-dir", str(tmp_path), "demo"])


def test_o5_data_location_ignores_working_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("FINN_DATA_DIR", raising=False)
    here = default_data_dir()
    monkeypatch.chdir(tmp_path)
    assert default_data_dir() == here
    monkeypatch.setenv("FINN_DATA_DIR", str(tmp_path / "x"))
    assert Settings().data_dir == tmp_path / "x"


@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_bad_port(monkeypatch, value):
    monkeypatch.setenv("FINN_PORT", value)
    with pytest.raises(SystemExit):
        Settings.from_env()
