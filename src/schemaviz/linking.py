"""How keys travel between tables when the database assigns them."""

from __future__ import annotations

from .core.graph import fk_is_nullable
from .core.model import ForeignKey
from .core.planner import Plan


class Links:
    """Answers questions about generated keys and references that close a cycle."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self._roots: dict[tuple[str, str], str | None] = {}

    def identity(self, table: str) -> str | None:
        """The column of a table whose value the database assigns, if any."""
        columns = self.plan.tables[table].columns.values()
        return next((c.column.name for c in columns if c.role == "identity"), None)

    def root(self, table: str, column: str) -> str | None:
        """The table whose generated key ends up in this column, if any.

        Follows references through other references, so that a tenant id copied over
        several levels is still translated.
        """
        key = (table, column)
        if key not in self._roots:
            self._roots[key] = None  # ends the walk on a loop
            if self.identity(table) == column:
                self._roots[key] = table
            else:
                for fk in self.plan.tables[table].foreign_keys:
                    if column in fk.columns:
                        target = fk.ref_columns[fk.columns.index(column)]
                        found = self.root(fk.ref_table, target)
                        if found:
                            self._roots[key] = found
                            break
        return self._roots[key]

    def late(self, table: str, fk: ForeignKey, *, explicit_keys: bool) -> bool:
        """True when a reference is written as NULL first and updated afterwards.

        ``explicit_keys`` means that key values are written literally (SQL export), so a
        row may point at an earlier row of its own table straight away.
        """
        item = self.plan.tables[table]
        if fk in item.deferred:
            return fk_is_nullable(item.table, fk)
        if fk.ref_table != table or explicit_keys:
            return False
        return any(self.root(table, c) == table for c in fk.columns)

    def late_columns(self, table: str, *, explicit_keys: bool) -> list[str]:
        """Columns to leave empty on insert."""
        item = self.plan.tables[table]
        kept = {
            c
            for fk in item.foreign_keys
            if not self.late(table, fk, explicit_keys=explicit_keys)
            for c in fk.columns
        }
        return [
            c
            for fk in item.foreign_keys
            if self.late(table, fk, explicit_keys=explicit_keys)
            for c in fk.columns
            if c not in kept and item.table.column(c).nullable
        ]

    def needs_deferral(self) -> bool:
        return any(
            not fk_is_nullable(item.table, fk)
            for item in self.plan.tables.values()
            for fk in item.deferred
        )

    def is_referenced(self, table: str) -> bool:
        return any(
            fk.ref_table == table for item in self.plan.tables.values() for fk in item.foreign_keys
        )
