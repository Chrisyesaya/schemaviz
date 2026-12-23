"""Real databases. SQLite always runs; the others need a server.

PostgreSQL uses SCHEMAVIZ_TEST_POSTGRES when set, and otherwise a private server
started from a Python package. MySQL, MariaDB and SQL Server need the matching variable.
Every variable must point to a disposable database whose name contains "test".
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa

VARIABLES = {
    "postgresql": "SCHEMAVIZ_TEST_POSTGRES",
    "mysql": "SCHEMAVIZ_TEST_MYSQL",
    "mariadb": "SCHEMAVIZ_TEST_MARIADB",
    "mssql": "SCHEMAVIZ_TEST_MSSQL",
}
ENGINES = [
    "sqlite",
    pytest.param("postgresql", marks=pytest.mark.postgres),
    pytest.param("mysql", marks=pytest.mark.mysql),
    pytest.param("mariadb", marks=pytest.mark.mysql),
    pytest.param("mssql", marks=pytest.mark.mssql),
]


@pytest.fixture(scope="session")
def embedded_postgres() -> Iterator[str]:
    pgserver = pytest.importorskip("pixeltable_pgserver")
    directory = Path(tempfile.mkdtemp(prefix="svpg"))
    try:
        server = pgserver.get_server(directory, cleanup_mode="stop")
    except Exception as exc:
        shutil.rmtree(directory, ignore_errors=True)
        if os.environ.get("CI"):
            raise
        pytest.skip(f"embedded PostgreSQL did not start: {exc}")
    yield server.get_uri()
    server.cleanup()
    shutil.rmtree(directory, ignore_errors=True)


def _server_url(dialect: str, request: pytest.FixtureRequest) -> sa.URL:
    value = os.environ.get(VARIABLES[dialect])
    if value:
        url = sa.make_url(value)
        assert "test" in (url.database or ""), "integration tests need a disposable test database"
        return url
    if dialect == "postgresql":
        url = sa.make_url(request.getfixturevalue("embedded_postgres"))
        return url.set(drivername="postgresql+psycopg")
    pytest.skip(f"set {VARIABLES[dialect]} to test {dialect}")


@pytest.fixture(params=ENGINES)
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[sa.URL]:
    """A new, empty database on each engine."""
    dialect = request.param
    if dialect == "sqlite":
        path = tmp_path / "integration_test.db"
        path.touch()
        yield sa.make_url(f"sqlite:///{path.as_posix()}")
        return
    server = _server_url(dialect, request)
    name = f"sv_test_{uuid.uuid4().hex[:10]}"
    admin = sa.create_engine(server, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)
    with admin.connect() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {name}")
    yield server.set(database=name)
    with admin.connect() as connection:
        force = " WITH (FORCE)" if dialect == "postgresql" else ""
        connection.exec_driver_sql(f"DROP DATABASE {name}{force}")
    admin.dispose()
