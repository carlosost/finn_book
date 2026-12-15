"""Where things live and how the server listens. Never depends on the working directory."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 8050
LOOPBACK = "127.0.0.1"


def default_data_dir() -> Path:
    if override := os.environ.get("FINN_DATA_DIR"):
        return Path(override).expanduser().resolve()
    # Never inside the repository: `git clean -fdX` deletes ignored files, database and backups included.
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MyBudget"
    if (xdg := os.environ.get("XDG_DATA_HOME")) and Path(xdg).is_absolute():
        return Path(xdg) / "mybudget"
    return Path.home() / ".local" / "share" / "mybudget"


def previous_data_dir() -> Path:
    """Where versions before 1.0 kept the data."""
    root = Path(__file__).resolve().parents[2]
    return root / "data" if (root / "pyproject.toml").is_file() else Path.home() / ".finn_book"


def _env_port(name: str, fallback: int) -> int:
    raw = os.environ.get(name) or str(fallback)
    if not raw.isdecimal() or not 0 < int(raw) < 65536:
        raise SystemExit(f"{name} inválida: {raw!r}")
    return int(raw)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = LOOPBACK
    port: int = DEFAULT_PORT
    # The port the browser uses; differs from `port` behind a Docker port mapping.
    public_port: int = DEFAULT_PORT
    # How to turn quotes on depends on how the app is being run.
    quotes_howto: str = "make serve-quotes"

    @classmethod
    def from_env(cls) -> "Settings":
        port = _env_port("FINN_PORT", DEFAULT_PORT)
        return cls(
            host=os.environ.get("FINN_HOST") or LOOPBACK,
            port=port,
            public_port=_env_port("FINN_PUBLIC_PORT", port),
            quotes_howto=os.environ.get("FINN_QUOTES_HOWTO") or "make serve-quotes",
        )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "finn_book.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def allowed_hosts(self) -> frozenset[str]:
        hosts = {f"{name}:{self.public_port}" for name in (LOOPBACK, "localhost")}
        if self.public_port == 80:
            hosts |= {LOOPBACK, "localhost"}
        return frozenset(hosts)
