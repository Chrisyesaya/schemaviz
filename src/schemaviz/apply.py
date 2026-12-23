"""Insert a generated dataset in one transaction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from .adapters.base import Adapter
from .core.engine import Batch, Engine, Row
from .core.planner import Plan
from .errors import ApplyError
from .linking import Links

Progress = Callable[[str, int], None]


@dataclass
class ApplyResult:
    inserted: dict[str, int] = field(default_factory=dict)
    #: Total rows per table after the run.
    totals: dict[str, int] = field(default_factory=dict)
    linked: int = 0


class _Writer:
    def __init__(self, adapter: Adapter, plan: Plan, connection: Connection) -> None:
        self.adapter = adapter
        self.plan = plan
        self.connection = connection
        self.links = Links(plan)
        #: Position in the run -> key assigned by the database.
        self.ids: dict[str, list[Any]] = {}
        self.pending: dict[str, list[tuple[Any, Row]]] = {}
        self.sources = {n: adapter.sql_table(t.table) for n, t in plan.tables.items()}
        self.late = {
            n: self.links.late_columns(n, explicit_keys=False)
            for n, t in plan.tables.items()
            if not t.use_existing
        }
        self.linked = 0

    def write(self, batch: Batch) -> None:
        name = batch.table
        table = self.plan.tables[name].table
        identity = self.links.identity(name)
        late = self.late[name]
        roots = {
            c: root
            for c in batch.rows[0]
            if c != identity and c not in late and (root := self.links.root(name, c))
        }
        rows, updates = [], []
        for source in batch.rows:
            row = dict(source)
            if identity:
                del row[identity]
            for column, root in roots.items():
                if row[column] is not None:
                    row[column] = self.ids[root][row[column] - 1]
            if late:
                updates.append({c: row[c] for c in late})
                row.update(dict.fromkeys(late))
            rows.append(row)

        if identity and (late or self.links.is_referenced(name)):
            keys = self.adapter.insert_returning(
                self.connection, self.sources[name], rows, identity
            )
            if len(keys) != len(rows):
                raise ApplyError(
                    f"{name}: the database returned {len(keys)} keys for {len(rows)} rows."
                )
            self.ids.setdefault(name, []).extend(keys)
        elif rows[0]:
            self.connection.execute(sa.insert(self.sources[name]), rows)
            keys = []
        else:
            for _ in rows:
                self.connection.execute(sa.insert(self.sources[name]).values())
            keys = []
        for i, values in enumerate(updates):
            if any(v is not None for v in values.values()):
                key = keys[i] if identity else tuple(rows[i][c] for c in table.primary_key)
                self.pending.setdefault(name, []).append((key, values))

    def link(self) -> None:
        """Fill in the references that had to wait for their target."""
        for name, updates in self.pending.items():
            late = self.late[name]
            roots = {c: self.links.root(name, c) for c in late}
            resolved = []
            for key, values in updates:
                row = {}
                for column in late:
                    value, root = values[column], roots[column]
                    row[column] = self.ids[root][value - 1] if value is not None and root else value
                resolved.append((key if isinstance(key, tuple) else (key,), row))
            keys = [self.links.identity(name)] if self.links.identity(name) else None
            keys = keys or list(self.plan.tables[name].table.primary_key)
            if len(keys) == 1 and self.adapter.link_batch > 1:
                self._update_many(self.sources[name], str(keys[0]), late, resolved)
            else:
                self._update_each(self.sources[name], [str(k) for k in keys], late, resolved)
            self.linked += len(resolved)

    def _update_many(
        self, source: sa.Table, key: str, late: list[str], updates: list[tuple[Any, Row]]
    ) -> None:
        """One statement for many rows. A statement per row is slow over a network."""
        # SQL Server allows 2,100 parameters in a statement.
        size = min(self.adapter.link_batch, 2000 // (2 * len(late) + 1))
        column = source.c[key]
        for start in range(0, len(updates), size):
            part = [(k[0], row) for k, row in updates[start : start + size]]
            values = {
                c: sa.case(
                    *(
                        (column == k, sa.literal(row[c], source.c[c].type))
                        for k, row in part
                        if row[c] is not None
                    )
                )
                for c in late
                if any(row[c] is not None for _, row in part)
            }
            statement = sa.update(source).where(column.in_([k for k, _ in part])).values(values)
            self.connection.execute(statement)

    def _update_each(
        self, source: sa.Table, keys: list[str], late: list[str], updates: list[tuple[Any, Row]]
    ) -> None:
        def bind(prefix: str, index: int, column: str) -> Any:
            return sa.bindparam(f"{prefix}{index}", type_=source.c[column].type)

        statement = (
            sa.update(source)
            .where(*(source.c[c] == bind("k", i, c) for i, c in enumerate(keys)))
            .values({c: bind("v", i, c) for i, c in enumerate(late)})
        )
        parameters = [
            {f"k{i}": k for i, k in enumerate(key)} | {f"v{i}": row[c] for i, c in enumerate(late)}
            for key, row in updates
        ]
        self.connection.execute(statement, parameters)


def apply_plan(
    adapter: Adapter, plan: Plan, engine: Engine, progress: Progress | None = None
) -> ApplyResult:
    """Run the whole plan, or change nothing. Safety checks happen before this point."""
    active = [t for t in plan.tables.values() if not t.use_existing]
    adapter.refuse_unsafe_tables([t.table for t in active])
    result = ApplyResult()
    current = "(starting the transaction)"
    try:
        with adapter.writing() as connection:
            writer = _Writer(adapter, plan, connection)
            before = {t.table.name: adapter.count_rows(connection, t.table) for t in active}
            if writer.links.needs_deferral():
                connection.exec_driver_sql(
                    "PRAGMA defer_foreign_keys = ON"
                    if adapter.dialect == "sqlite"
                    else "SET CONSTRAINTS ALL DEFERRED"
                )
            for batch in engine.batches():
                current = batch.table
                writer.write(batch)
                result.inserted[current] = result.inserted.get(current, 0) + len(batch.rows)
                if progress:
                    progress(current, len(batch.rows))
            current = "(linking circular references)"
            writer.link()
            result.linked = writer.linked
            for item in active:
                current = item.table.name
                total = adapter.count_rows(connection, item.table)
                if total - before[current] != item.count:
                    raise ApplyError(
                        f"{current}: expected {item.count} new rows but found "
                        f"{total - before[current]}. The run was rolled back.",
                        suggestion="A trigger or another session may be changing the table.",
                    )
                result.totals[current] = total
            current = "(commit)"
    except SQLAlchemyError as exc:
        reason = adapter.scrub(str(getattr(exc, "orig", None) or exc)).strip()
        raise ApplyError(
            f"Inserting into {current} failed, and the whole run was rolled back. "
            f"The database said:\n  {reason}",
            suggestion="If the message mentions a duplicate, this seed may already be applied; "
            "try another --seed. Otherwise add a rule for the column it names.",
        ) from exc
    return result
