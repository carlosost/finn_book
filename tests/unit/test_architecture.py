import ast
from pathlib import Path

import pytest

import finn_book

ROOT = Path(finn_book.__file__).parent
FORBIDDEN = {
    "domain": (
        "finn_book.db",
        "finn_book.services",
        "finn_book.web",
        "finn_book.market",
        "sqlalchemy",
        "dash",
        "plotly",
    ),
    "db": ("finn_book.services", "finn_book.web", "finn_book.market", "dash", "plotly"),
    "services": ("finn_book.web", "dash", "plotly"),
    "web": ("sqlalchemy", "sqlite3", "finn_book.db.models"),
}


@pytest.mark.parametrize("layer", FORBIDDEN)
def test_dependency_direction(layer):
    for path in (ROOT / layer).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                bad = [b for b in FORBIDDEN[layer] if name == b or name.startswith(b + ".")]
                assert not bad, f"{path.relative_to(ROOT)} imports {name}"
