from __future__ import annotations

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from ..errors import ConnectionFailedError
from .base import Adapter
from .mssql import SQLServerAdapter
from .mysql import MariaDBAdapter, MySQLAdapter
from .postgresql import PostgreSQLAdapter
from .sqlite import SQLiteAdapter

ADAPTERS: dict[str, type[Adapter]] = {
    "sqlite": SQLiteAdapter,
    "postgresql": PostgreSQLAdapter,
    "mysql": MySQLAdapter,
    "mariadb": MariaDBAdapter,
    "mssql": SQLServerAdapter,
}


def open_adapter(url: str, schema: str | None = None) -> Adapter:
    """Choose an adapter from a SQLAlchemy URL. Does not connect yet."""
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        # The text may contain a password, so it is not repeated here.
        raise ConnectionFailedError(
            "The database URL is not valid.",
            suggestion="Expected something like postgresql://user:password@localhost:5432/mydb. "
            "Percent-encode special characters in the password.",
        ) from None
    if parsed.drivername == "postgres":
        parsed = parsed.set(drivername="postgresql")
    name = parsed.get_backend_name()
    if name not in ADAPTERS:
        raise ConnectionFailedError(
            f"Database '{name}' is not supported.",
            suggestion=f"Supported: {', '.join(ADAPTERS)}.",
        )
    return ADAPTERS[name](parsed, schema)
