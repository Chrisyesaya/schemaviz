from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine, Inspector

from ..core.model import Check, Kind, Table
from ..errors import SafetyError
from .base import Adapter


class MySQLAdapter(Adapter):
    dialect = "mysql"
    default_driver = "pymysql"
    driver_help = 'Install it with: pip install "schemaviz[mysql]"'

    def _create_engine(self, *, read_only: bool) -> Engine:
        return (
            super()
            ._create_engine(read_only=read_only)
            .execution_options(isolation_level="REPEATABLE READ")
        )

    def _begin_read_only(self, connection: Connection) -> None:
        connection.rollback()
        connection.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
        connection.commit()

    def _column(self, connection: Connection, table: str, raw: Any, primary: Any) -> Any:
        # MySQL has no boolean type: TINYINT(1) is the convention every ORM uses.
        if str(raw["type"]).upper().startswith(("TINYINT(1)", "BOOL")) or (
            type(raw["type"]).__name__ == "TINYINT"
            and getattr(raw["type"], "display_width", 0) == 1
        ):
            raw["type"] = sa.types.Boolean()
        column, checks = super()._column(connection, table, raw, primary)
        native = type(raw["type"]).__name__
        if native == "SET":  # filled with one member, which is always valid
            self._native_types[table, column.name] = raw["type"]
            values = tuple(raw["type"].values)
            column = replace(column, kind=Kind.ENUM, enum_values=values, length=None)
        elif native == "YEAR":
            column = replace(column, kind=Kind.INTEGER, min_int=1970, max_int=2026)
            self._native_types.pop((table, column.name), None)
        return column, checks

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        count = connection.scalar(
            sa.text(
                "SELECT count(*) FROM information_schema.triggers "
                "WHERE event_object_schema = coalesce(:s, database()) AND event_object_table = :t"
            ),
            {"t": name, "s": self.requested_schema},
        )
        if count:
            return [f"{count} trigger(s) may change or reject rows; triggers are not analyzed."]
        return []

    def insert_returning(
        self, connection: Connection, source: sa.Table, rows: list[dict[str, Any]], key: str
    ) -> list[Any]:
        # MySQL has no RETURNING. The transaction reads a fixed snapshot (REPEATABLE READ), so
        # rows above the previous maximum are exactly the ones inserted here, and
        # AUTO_INCREMENT hands out growing values in the order of the rows.
        column = source.c[key]
        highest = connection.scalar(sa.select(sa.func.max(column))) or 0
        connection.execute(sa.insert(source), rows)
        return list(connection.scalars(sa.select(column).where(column > highest).order_by(column)))

    def refuse_unsafe_tables(self, tables: Sequence[Table]) -> None:
        query = sa.text(
            "SELECT table_name, engine FROM information_schema.tables "
            "WHERE table_schema = coalesce(:s, database())"
        )
        with self.reading() as connection:
            engines = {
                row[0]: row[1] for row in connection.execute(query, {"s": self.requested_schema})
            }
        unsafe = [t.name for t in tables if (engines.get(t.name) or "InnoDB").lower() != "innodb"]
        if unsafe:
            raise SafetyError(
                "These tables do not support transactions, so a failed run could not be rolled "
                f"back: {', '.join(unsafe)}.",
                suggestion="Convert them to InnoDB, or use: schemaviz generate --format sql",
            )


class MariaDBAdapter(MySQLAdapter):
    dialect = "mariadb"

    def _checks(
        self, connection: Connection, inspector: Inspector, name: str, notes: list[str]
    ) -> list[Check]:
        # Reflection misses constraints that are written next to a column.
        rows = connection.execute(
            sa.text(
                "SELECT check_clause, constraint_name FROM information_schema.check_constraints "
                "WHERE constraint_schema = coalesce(:s, database()) AND table_name = :t "
                "ORDER BY constraint_name"
            ),
            {"t": name, "s": self.requested_schema},
        )
        return [Check(row[0], row[1]) for row in rows]

    def _table(self, connection: Connection, inspector: Inspector, name: str) -> Table:
        """MariaDB stores JSON as LONGTEXT with a json_valid() constraint."""
        table = super()._table(connection, inspector, name)
        json_columns, checks = set(), []
        for check in table.checks:
            match = re.fullmatch(r"\(*\s*json_valid\(`([^`]+)`\)\s*\)*", check.sql.strip())
            if match:
                json_columns.add(match.group(1))
            else:
                checks.append(check)
        for column in json_columns:
            self._native_types[name, column] = sa.types.JSON()
        columns = tuple(
            replace(c, kind=Kind.JSON, length=None) if c.name in json_columns else c
            for c in table.columns
        )
        return replace(table, columns=columns, checks=tuple(checks))
