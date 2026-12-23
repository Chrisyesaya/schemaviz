from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine, Inspector

from ..core.model import Check, Table, UniqueKey
from ..errors import ConnectionFailedError
from .base import Adapter, Target

_DDL_TOKEN = re.compile(
    r"""--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]"""
    r"""|[A-Za-z_][\w$]*|[()]|\s+|.""",
    re.DOTALL,
)


def find_checks(ddl: str) -> list[Check]:
    """Extract CHECK expressions from CREATE TABLE. SQLite keeps them only as text."""
    tokens = [t for t in _DDL_TOKEN.findall(ddl) if not t.startswith(("--", "/*"))]
    result: list[Check] = []
    words: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token.isspace():
            continue
        if token.upper() != "CHECK":
            words.append(token)
            continue
        while i < len(tokens) and tokens[i].isspace():
            i += 1
        depth, start = 0, i
        while i < len(tokens):
            depth += {"(": 1, ")": -1}.get(tokens[i], 0)
            i += 1
            if depth == 0:
                break
        named = len(words) >= 2 and words[-2].upper() == "CONSTRAINT"
        name = words[-1].strip('"`[]') if named else None
        result.append(Check("".join(tokens[start + 1 : i - 1]).strip(), name))
        words.append(")")
    return result


class SQLiteAdapter(Adapter):
    dialect = "sqlite"
    driver_help = "SQLite support is part of Python; reinstall Python with sqlite3."
    supports_deferral = True
    #: PRAGMA defer_foreign_keys postpones any reference to the commit, declared or not.
    always_deferrable = True

    @property
    def path(self) -> Path:
        name = self.url.database
        if not name or name == ":memory:":
            raise ConnectionFailedError(
                "An in-memory SQLite database cannot be shared with SchemaViz.",
                suggestion="Use a file, for example sqlite:///./dev.db",
            )
        return Path(name)

    @property
    def target(self) -> Target:
        path = self.path
        return Target("sqlite", None, None, path.name, self.requested_schema, None)

    def _create_engine(self, *, read_only: bool) -> Engine:
        path = self.path.resolve()
        if not path.is_file():
            raise ConnectionFailedError(
                f"SQLite file not found: {self.path}",
                suggestion="Paths are relative to the current directory. "
                "SchemaViz never creates a database.",
            )
        uri = f"file:{quote(path.as_posix())}?mode={'ro' if read_only else 'rw'}"

        def connect() -> sqlite3.Connection:
            connection = sqlite3.connect(uri, uri=True, isolation_level=None)
            connection.execute("PRAGMA foreign_keys = ON")
            return connection

        engine = sa.create_engine(
            "sqlite://", creator=connect, poolclass=sa.pool.NullPool, hide_parameters=True
        )

        # Without this, sqlite3 starts transactions late and deferral has no effect.
        @sa.event.listens_for(engine, "begin")
        def _begin(connection: Connection) -> None:
            connection.exec_driver_sql("BEGIN")

        return engine

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        triggers = connection.scalar(
            sa.text("SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :t"),
            {"t": name},
        )
        if triggers:
            return [f"{triggers} trigger(s) may change or reject rows; triggers are not analyzed."]
        return []

    def _unique_keys(self, inspector: Inspector, name: str, notes: list[str]) -> list[UniqueKey]:
        # SQLAlchemy finds inline UNIQUE by matching the DDL text and misses forms such as
        # "VARCHAR(120) UNIQUE". The index catalog is authoritative.
        connection = inspector.bind
        if not isinstance(connection, Connection):  # pragma: no cover - always a connection here
            return super()._unique_keys(inspector, name, notes)
        found: dict[frozenset[str], UniqueKey] = {}
        indexes = connection.execute(
            sa.text(
                'SELECT name, origin, partial FROM pragma_index_list(:t) WHERE "unique" = 1 '
                "ORDER BY name"
            ),
            {"t": name},
        ).all()
        for index, origin, partial in indexes:
            if origin == "pk":
                continue
            columns = tuple(
                connection.scalars(
                    sa.text("SELECT name FROM pragma_index_info(:i) ORDER BY seqno"), {"i": index}
                )
            )
            if None in columns:
                notes.append(
                    f"unique index {index} uses an expression and is not enforced "
                    "during generation; the database will reject duplicates."
                )
                continue
            if partial:
                notes.append(f"partial unique index {index} is treated as unique for all rows.")
            found.setdefault(frozenset(columns), UniqueKey(columns, index))
        return list(found.values())

    def _checks(
        self, connection: Connection, inspector: Inspector, name: str, notes: list[str]
    ) -> list[Check]:
        sql = connection.scalar(
            sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": name}
        )
        return find_checks(sql or "")

    def _table(self, connection: Connection, inspector: Inspector, name: str) -> Table:
        table = super()._table(connection, inspector, name)
        # SQLite assigns a key only for a column declared exactly INTEGER PRIMARY KEY in a
        # rowid table. Reflection turns INT into INTEGER, so read the declaration itself:
        # leaving out an INT key would silently store NULL.
        declared = connection.execute(
            sa.text("SELECT name, upper(type) FROM pragma_table_info(:t) WHERE pk > 0"), {"t": name}
        ).all()
        sql = connection.scalar(
            sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": name}
        )
        without_rowid = re.search(r"\)[^)]*\bwithout\s+rowid\b[^)]*$", sql or "", re.IGNORECASE)
        rowid_alias = (
            declared[0][0]
            if len(declared) == 1 and declared[0][1] == "INTEGER" and not without_rowid
            else None
        )
        return replace(
            table, columns=tuple(replace(c, auto=c.name == rowid_alias) for c in table.columns)
        )
