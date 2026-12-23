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
            source = self.sources[name]
            identity = self.links.identity(name)
            where = [identity] if identity else list(self.plan.tables[name].table.primary_key)
            late = self.late[name]
            statement = (
                sa.update(source)
                .where(
                    *(
                        source.c[c] == sa.bindparam(f"k{i}", type_=source.c[c].type)
                        for i, c in enumerate(where)
                    )
                )
                .values(
                    {c: sa.bindparam(f"v{i}", type_=source.c[c].type) for i, c in enumerate(late)}
                )
            )
            parameters = []
            for key, values in updates:
                bound: Row = {f"k{i}": k for i, k in enumerate([key] if identity else key)}
                for i, column in enumerate(late):
                    value = values[column]
                    root = self.links.root(name, column)
                    if value is not None and root:
                        value = self.ids[root][value - 1]
                    bound[f"v{i}"] = value
                parameters.append(bound)
            self.connection.execute(statement, parameters)
            self.linked += len(parameters)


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
