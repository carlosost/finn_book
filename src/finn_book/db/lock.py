"""Only one process may own a data directory (macOS and Linux)."""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from finn_book.domain.errors import ConflictError


@contextmanager
def data_dir_lock(data_dir: Path) -> Iterator[None]:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data_dir / ".lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ConflictError(
                f"O MyBudget já está usando {data_dir}. Pare o servidor antes de executar este comando."
            ) from error
        yield
