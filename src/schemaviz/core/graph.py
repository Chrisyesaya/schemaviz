"""Dependency ordering, including circular foreign keys."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .model import DatabaseSchema, ForeignKey, Table


@dataclass(frozen=True)
class Ordering:
    order: tuple[str, ...]
    #: Foreign keys that point at a table generated later: (table, foreign key).
    deferred: tuple[tuple[str, ForeignKey], ...]
    cycles: tuple[tuple[str, ...], ...]


def fk_is_nullable(table: Table, fk: ForeignKey) -> bool:
    """True when the reference can be left empty by nulling a non-key column."""
    return any(table.column(c).nullable and c not in table.primary_key for c in fk.columns)


def required_closure(schema: DatabaseSchema, selected: Iterable[str]) -> list[str]:
    """Add every table that the selection needs through a mandatory foreign key."""
    result = dict.fromkeys(selected)
    queue = list(result)
    while queue:
        table = schema.tables[queue.pop()]
        for fk in table.foreign_keys:
            if fk.ref_table in schema.tables and fk.ref_table not in result:  # noqa: SIM102
                if not fk_is_nullable(table, fk):
                    result[fk.ref_table] = None
                    queue.append(fk.ref_table)
    return [name for name in schema.tables if name in result]


def _components(nodes: list[str], edges: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components, iterative, parents first."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[list[str]] = []
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(edges[root]))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        while work:
            node, targets = work[-1]
            advanced = False
            for target in targets:
                if target not in index:
                    index[target] = low[target] = len(index)
                    stack.append(target)
                    on_stack.add(target)
                    work.append((target, iter(edges[target])))
                    advanced = True
                    break
                if target in on_stack:
                    low[node] = min(low[node], index[target])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                result.append(sorted(component))
    return result


def order_tables(schema: DatabaseSchema, tables: Iterable[str]) -> Ordering:
    """Order tables so parents come first, breaking cycles at the safest reference."""
    names = sorted(tables)
    chosen = set(names)
    cut: list[tuple[str, ForeignKey]] = []
    cycles: list[tuple[str, ...]] = []

    def edges_of(members: set[str]) -> dict[str, list[str]]:
        return {
            name: sorted(
                {
                    fk.ref_table
                    for fk in schema.tables[name].foreign_keys
                    if fk.ref_table in members and fk.ref_table != name and (name, fk) not in cut
                }
            )
            for name in members
        }

    def resolve(members: list[str], *, record: bool) -> list[str]:
        ordered: list[str] = []
        for component in _components(members, edges_of(set(members))):
            if len(component) == 1:
                ordered.extend(component)
                continue
            if record:
                cycles.append(tuple(component))
            candidates = [
                (name, fk)
                for name in component
                for fk in schema.tables[name].foreign_keys
                if fk.ref_table in component and fk.ref_table != name and (name, fk) not in cut
            ]
            # Prefer a nullable reference (insert, then update), then a deferrable one.
            candidates.sort(
                key=lambda item: (
                    not fk_is_nullable(schema.tables[item[0]], item[1]),
                    not item[1].deferrable,
                    item[0],
                    item[1].columns,
                )
            )
            cut.append(candidates[0])
            ordered.extend(resolve(component, record=False))
        return ordered

    order = resolve(names, record=True)
    position = {name: i for i, name in enumerate(order)}
    deferred = tuple(
        (name, fk)
        for name in order
        for fk in schema.tables[name].foreign_keys
        if fk.ref_table in chosen
        and fk.ref_table != name
        and position[fk.ref_table] > position[name]
    )
    return Ordering(tuple(order), deferred, tuple(cycles))


def to_mermaid(schema: DatabaseSchema) -> str:
    """Render the relationship graph as a Mermaid ER diagram."""

    def ident(text: str) -> str:
        return "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in text) or "_"

    lines = ["erDiagram"]
    for table in schema.tables.values():
        lines.append(f"    {ident(table.name)} {{")
        fk_columns = {c for fk in table.foreign_keys for c in fk.columns}
        for col in table.columns:
            marks = [
                mark
                for mark, on in (
                    ("PK", col.name in table.primary_key),
                    ("FK", col.name in fk_columns),
                )
                if on
            ]
            lines.append(f"        {col.kind.value} {ident(col.name)} {', '.join(marks)}".rstrip())
        lines.append("    }")
    for table in schema.tables.values():
        for fk in table.foreign_keys:
            left = "|o" if fk_is_nullable(table, fk) else "||"
            label = ", ".join(fk.columns).replace('"', "'")
            lines.append(f'    {ident(fk.ref_table)} {left}--o{{ {ident(table.name)} : "{label}"')
    return "\n".join(lines) + "\n"
