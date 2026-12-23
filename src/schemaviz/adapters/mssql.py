from __future__ import annotations

from dataclasses import replace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine, Inspector

from ..core.model import Check, Column
from .base import Adapter


class SQLServerAdapter(Adapter):
    dialect = "mssql"
    default_driver = "pymssql"
    driver_help = 'Install it with: pip install "schemaviz[mssql]"'
    limitations = (
        "SQL Server cannot enforce a read-only session; inspection only issues SELECT statements.",
    )

    def _create_engine(self, *, read_only: bool) -> Engine:
        engine = super()._create_engine(read_only=read_only)
        # The driver sends executemany() row by row. SQLAlchemy can combine the rows into
        # multi-row INSERT statements, which it otherwise does only to return keys.
        engine.dialect.use_insertmanyvalues_wo_returning = True
        return engine

    def _object(self, name: str) -> dict[str, Any]:
        return {"t": name, "s": self.requested_schema}

    def _column(
        self, connection: Connection, table: str, raw: dict[str, Any], primary: tuple[str, ...]
    ) -> tuple[Column, list[Check]]:
        column, checks = super()._column(connection, table, raw, primary)
        native = type(raw["type"]).__name__
        if native in {"ROWVERSION", "TIMESTAMP"}:  # a counter, not a time
            column = replace(column, generated=True)
        elif native == "TINYINT":  # the only unsigned integer of SQL Server
            column = replace(column, min_int=0, max_int=255)
        return column, checks

    def _unique_constraints(self, inspector: Inspector, name: str) -> list[Any]:
        # SQLAlchemy does not reflect them here, but SQL Server backs each one with a unique
        # index, which the shared code reads.
        return []

    def _checks(
        self, connection: Connection, inspector: Inspector, name: str, notes: list[str]
    ) -> list[Check]:
        rows = connection.execute(
            sa.text(
                "SELECT c.name, c.definition FROM sys.check_constraints c "
                "JOIN sys.tables t ON t.object_id = c.parent_object_id "
                "WHERE t.name = :t AND t.schema_id = SCHEMA_ID(coalesce(:s, SCHEMA_NAME())) "
                "AND c.is_disabled = 0 ORDER BY c.name"
            ),
            self._object(name),
        )
        return [Check(row[1], row[0]) for row in rows]

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        count = connection.scalar(
            sa.text(
                "SELECT count(*) FROM sys.triggers g "
                "JOIN sys.tables t ON t.object_id = g.parent_id "
                "WHERE t.name = :t AND t.schema_id = SCHEMA_ID(coalesce(:s, SCHEMA_NAME()))"
            ),
            self._object(name),
        )
        if count:
            return [f"{count} trigger(s) may change or reject rows; triggers are not analyzed."]
        return []
