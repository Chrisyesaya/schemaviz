from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(autouse=True)
def _neutral_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tests must not depend on the developer's shell or on a local schemaviz.yaml."""
    from schemaviz.safety import _ENVIRONMENT_VARIABLES

    for name in (*_ENVIRONMENT_VARIABLES, "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def make_db(tmp_path: Path):
    """Create a SQLite file from DDL and return its URL."""

    def make(ddl: str, name: str = "dev.db") -> str:
        path = tmp_path / name
        connection = sqlite3.connect(path)
        connection.executescript(ddl)
        connection.close()
        return f"sqlite:///{path.as_posix()}"

    return make


@pytest.fixture
def shop(make_db) -> str:
    return make_db((EXAMPLES / "shop.sql").read_text(encoding="utf-8"))
