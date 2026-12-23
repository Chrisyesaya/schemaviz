"""Read-only integrity checks against a live database."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa

from .adapters.base import Adapter
from .core.checks import Node, UnsupportedCheck, parse_check
from .core.generators import coerce
from .core.model import DatabaseSchema, Table
from .core.validate import CheckResult, Report
from .errors import SchemaVizError

_FUNCTIONS: dict[str, Any] = {
    "length": sa.func.length, "lower": sa.func.lower, "upper": sa.func.upper,
    "trim": sa.func.trim, "abs": sa.func.abs, "coalesce": sa.func.coalesce,
}  # fmt: skip


def to_sql(node: Node, source: Any, table: Table, dialect: str, like: str | None = None) -> Any:
    """Compile a parsed constraint to a SQLAlchemy expression with bound values.

    ``like`` names the column a literal is compared with, so that it is bound with the
    type of that column.
    """

    def walk(child: Node, near: str | None = None) -> Any:
        return to_sql(child, source, table, dialect, near)

    def pair(left: Node, right: Node) -> tuple[Any, Any]:
        left_name = left.args[0] if left.op == "col" else None
        right_name = right.args[0] if right.op == "col" else None
        return walk(left, right_name), walk(right, left_name)

    op, args = node.op, node.args
    if op == "col":
        return source.c[args[0]]
    if op == "lit":
        if like is None or args[0] is None:
            return sa.literal(args[0]) if args[0] is not None else sa.null()
        column = table.column(like)
        return sa.literal(coerce(args[0], column), source.c[like].type)
    if op == "and":
        return sa.and_(*(walk(a) for a in args))
    if op == "or":
        return sa.or_(*(walk(a) for a in args))
    if op == "not":
        return sa.not_(walk(args[0]))
    if op == "isnull":
        return walk(args[0]).is_(None)
    if op == "in":
        return sa.or_(*(walk(Node("cmp", ("=", args[0], item))) for item in args[1:]))
    if op == "like":
        return walk(args[0]).like(walk(args[1]))
    if op == "cmp":
        left, right = pair(args[1], args[2])
        return left.op(args[0], is_comparison=True)(right)
    if op == "math":
        left, right = pair(args[1], args[2])
        return left.op(args[0])(right)
    if op == "call":
        name = args[0]
        function = _FUNCTIONS[name]
        if name == "length":
            function = {"mssql": sa.func.len, "mysql": sa.func.char_length,
                        "mariadb": sa.func.char_length}.get(dialect, function)  # fmt: skip
        return function(*(walk(a) for a in args[1:]))
    raise UnsupportedCheck(op)


def verify_database(
    adapter: Adapter,
    schema: DatabaseSchema,
    tables: Iterable[str] | None = None,
    expected: Mapping[str, int] | None = None,
) -> Report:
    """Count violations of every constraint. ``expected`` holds minimum row counts."""
    report = Report()
    names = list(tables) if tables is not None else list(schema.tables)
    count = sa.select(sa.func.count())

    def measure(table: str, rule: str, query: Any) -> None:
        # Each query has its own connection: one that fails must not affect the next.
        try:
            with adapter.reading() as connection:
                report.results.append(CheckResult(table, rule, int(connection.scalar(query) or 0)))
        except SchemaVizError:
            report.results.append(CheckResult(table, rule, 0, checked=False))

    for name in names:
        table = schema.tables[name]
        source = adapter.sql_table(table)
        with adapter.reading() as connection:
            report.counts[name] = adapter.count_rows(connection, table)
        if expected and name in expected:
            missing = max(0, expected[name] - report.counts[name])
            report.results.append(CheckResult(name, "row count", missing))

        required = [c.name for c in table.columns if not c.nullable]
        if required:
            broken = sa.or_(*(source.c[c].is_(None) for c in required))
            measure(name, "not null", count.select_from(source).where(broken))

        for key in table.all_unique_keys:
            columns = [source.c[c] for c in key.columns]
            repeated = (
                sa.select(sa.literal(1).label("x"))
                .select_from(source)
                .where(*(c.is_not(None) for c in columns))
                .group_by(*columns)
                .having(sa.func.count() > 1)
                .subquery()
            )
            measure(name, f"unique ({', '.join(key.columns)})", count.select_from(repeated))

        for fk in table.foreign_keys:
            rule = f"reference ({', '.join(fk.columns)}) -> {fk.ref_table}"
            if fk.ref_table not in schema.tables:
                report.results.append(CheckResult(name, rule, 0, checked=False))
                continue
            child = source.alias("child")
            parent = adapter.sql_table(schema.tables[fk.ref_table]).alias("parent")
            found = sa.exists().where(
                *(
                    parent.c[r] == child.c[c]
                    for c, r in zip(fk.columns, fk.ref_columns, strict=True)
                )
            )
            filled = [child.c[c].is_not(None) for c in fk.columns]
            measure(name, rule, count.select_from(child).where(*filled, ~found))

        for check in table.checks:
            rule = f"check {check.name or check.sql}"
            try:
                node = parse_check(check.sql, [c.name for c in table.columns])
                condition = to_sql(node, source, table, adapter.dialect)
            except (UnsupportedCheck, ValueError, ArithmeticError):
                report.results.append(CheckResult(name, rule, 0, checked=False))
                continue
            measure(name, rule, count.select_from(source).where(sa.not_(condition)))
    return report
