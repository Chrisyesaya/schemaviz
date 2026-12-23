from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from .base import Adapter


class PostgreSQLAdapter(Adapter):
    dialect = "postgresql"
    default_driver = "psycopg"
    driver_help = 'Install it with: pip install "schemaviz[postgres]"'
    supports_deferral = True

    def _begin_read_only(self, connection: Connection) -> None:
        connection.execute(sa.text("SET TRANSACTION READ ONLY"))

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        row = connection.execute(
            sa.text(
                "SELECT (SELECT count(*) FROM pg_trigger"
                " WHERE tgrelid = c.oid AND NOT tgisinternal),"
                " (SELECT count(*) FROM pg_constraint WHERE conrelid = c.oid AND contype = 'x'),"
                " c.relrowsecurity"
                " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relname = :t AND n.nspname = coalesce(:s, current_schema())"
            ),
            {"t": name, "s": self.requested_schema},
        ).first()
        notes: list[str] = []
        if row is None:
            return notes
        if row[0]:
            notes.append(
                f"{row[0]} trigger(s) may change or reject rows; triggers are not analyzed."
            )
        if row[1]:
            notes.append(f"{row[1]} exclusion constraint(s) are not taken into account.")
        if row[2]:
            notes.append("row-level security is enabled and may reject inserts.")
        return notes
