"""Turn a schema and a configuration into an explicit, reviewable plan."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..errors import ConfigError, PlanError
from .checks import HintSet, Node, UnsupportedCheck, parse_check
from .generators import ColumnContext, Registry
from .generators import registry as default_registry
from .graph import fk_is_nullable, order_tables, required_closure
from .infer import infer
from .model import Column, DatabaseSchema, ForeignKey, Kind, Table
from .pools import Pools
from .rng import stream

#: How often each parent is referenced: at random, in equal shares, or a few very often.
DISTRIBUTIONS = ("uniform", "even", "skewed")


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" stops generation; "warning" and "info" do not
    table: str
    message: str
    suggestion: str | None = None
    column: str | None = None


@dataclass
class ColumnPlan:
    column: Column
    #: "generator", "foreign_key", "identity", "derived" or "omitted"
    role: str
    generator: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    source: str = "type"
    null_probability: float = 0.0
    derived: Node | None = None


@dataclass
class TablePlan:
    table: Table
    count: int
    columns: dict[str, ColumnPlan]
    foreign_keys: tuple[ForeignKey, ...]
    #: References that cannot be made in this run and stay NULL.
    empty_foreign_keys: tuple[ForeignKey, ...]
    #: References to rows that are inserted later in the run.
    deferred: tuple[ForeignKey, ...]
    checks: list[tuple[str, Node]]
    hints: HintSet
    use_existing: bool = False


@dataclass
class Plan:
    schema: DatabaseSchema
    config: Config
    order: tuple[str, ...]
    tables: dict[str, TablePlan]
    cycles: tuple[tuple[str, ...], ...]
    issues: list[Issue]
    registry: Registry

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def total_rows(self) -> int:
        return sum(t.count for t in self.tables.values() if not t.use_existing)

    @property
    def estimated_bytes(self) -> int:
        """A rough size of the dataset as text."""
        total = 0
        for item in self.tables.values():
            if item.use_existing:
                continue
            width = 0
            for col in item.columns.values():
                if col.role == "omitted":
                    continue
                size = {Kind.STRING: 24, Kind.UUID: 36, Kind.JSON: 60, Kind.DATETIME: 20}
                width += min(size.get(col.column.kind, 8), col.column.length or 1000) + 3
            total += width * item.count
        return total

    def raise_for_errors(self) -> None:
        if self.errors:
            lines = [
                f"  - {i.table}{'.' + i.column if i.column else ''}: {i.message}"
                for i in self.errors
            ]
            suggestion = next((i.suggestion for i in self.errors if i.suggestion), None)
            raise PlanError(
                "This plan cannot be generated safely:\n" + "\n".join(lines), suggestion=suggestion
            )


def _unknown(kind: str, name: str, known: list[str], where: str = "") -> ConfigError:
    close = difflib.get_close_matches(name, known, n=1)
    return ConfigError(
        f"Unknown {kind} '{name}'{where}.",
        suggestion=f"Did you mean '{close[0]}'?" if close else f"Known: {', '.join(known[:12])}.",
    )


class _Planner:
    def __init__(self, schema: DatabaseSchema, config: Config, registry: Registry) -> None:
        self.schema = schema
        self.config = config
        self.registry = registry
        self.issues: list[Issue] = []

    def add(self, severity: str, table: str, message: str, **extra: Any) -> None:
        self.issues.append(Issue(severity, table, message, **extra))

    def select(self) -> list[str]:
        known = list(self.schema.tables)
        include = self.config.include
        named = include if isinstance(include, list) else []
        for name in [*named, *self.config.tables, *self.config.exclude]:
            if name not in self.schema.tables:
                raise _unknown("table", name, known)
        if include != "all":
            wanted = named or self.config.tables
            chosen = [n for n in wanted if n not in self.config.exclude]
        else:
            chosen = [n for n in known if n not in self.config.exclude]
        if not chosen:
            raise PlanError("No tables to generate.", suggestion="Check 'include' and 'exclude'.")
        # A table that reuses existing rows needs none of its own parents.
        own = [n for n in chosen if not self._existing(n)]
        needed = set(chosen)
        for name in required_closure(self.schema, own):
            if name in needed:
                continue
            if name in self.config.exclude:
                self.add(
                    "error",
                    name,
                    "is excluded, but a selected table has a mandatory reference to it.",
                    suggestion=f"Include '{name}', or set 'use_existing: true' for it.",
                )
            else:
                self.add("info", name, "added because a selected table requires it.")
            needed.add(name)
        return [n for n in known if n in needed]

    def _existing(self, name: str) -> bool:
        rule = self.config.tables.get(name)
        return bool(rule and rule.use_existing)

    def build(self) -> Plan:
        names = self.select()
        # Existing tables act as roots: their own references are irrelevant here.
        view = DatabaseSchema(
            self.schema.dialect,
            {
                n: Table(n, t.columns, t.primary_key) if self._existing(n) else t
                for n, t in self.schema.tables.items()
            },
        )
        ordering = order_tables(view, names)
        deferred: dict[str, list[ForeignKey]] = {}
        for name, fk in ordering.deferred:
            deferred.setdefault(name, []).append(fk)

        plans: dict[str, TablePlan] = {}
        for name in ordering.order:
            plans[name] = self.table(name, set(names), deferred.get(name, []))
        for plan in plans.values():
            self.capacity(plan, plans)
            self.trial_build(plan)
        for note in self.schema.notes:
            self.add("warning", "(schema)", note)
        return Plan(
            schema=self.schema,
            config=self.config,
            order=ordering.order,
            tables=plans,
            cycles=ordering.cycles,
            issues=self.issues,
            registry=self.registry,
        )

    # -- one table -----------------------------------------------------------
    def table(self, name: str, selected: set[str], deferred: list[ForeignKey]) -> TablePlan:
        table = self.schema.tables[name]
        rule = self.config.tables.get(name)
        count = self.config.generation.default_count
        if rule and rule.count is not None:
            count = rule.count
        if rule and rule.use_existing:
            return TablePlan(table, 0, {}, (), (), (), [], HintSet(), use_existing=True)

        for column in rule.columns if rule else {}:
            if not table.has_column(column):
                raise _unknown("column", column, [c.name for c in table.columns], f" in '{name}'")
        for note in table.notes:
            self.add("warning", name, note)

        checks, hints = self.checks(table)
        active, empty = self.foreign_keys(table, selected, deferred, rule)
        plan = TablePlan(
            table=table,
            count=count,
            columns={},
            foreign_keys=tuple(active),
            empty_foreign_keys=tuple(empty),
            deferred=tuple(fk for fk in deferred if fk in active),
            checks=checks,
            hints=hints,
        )
        fk_columns = {c for fk in active for c in fk.columns}
        empty_columns = {
            c
            for fk in empty
            for c in fk.columns
            if table.column(c).nullable and c not in fk_columns
        }
        unique_columns = {k.columns[0] for k in table.all_unique_keys if len(k.columns) == 1}
        for column_ in table.columns:
            plan.columns[column_.name] = self.column(
                table, column_, plan, fk_columns, empty_columns, unique_columns
            )
        return plan

    def checks(self, table: Table) -> tuple[list[tuple[str, Node]], HintSet]:
        parsed: list[tuple[str, Node]] = []
        hints = HintSet()
        for check in table.checks:
            try:
                node = parse_check(check.sql, [c.name for c in table.columns])
            except UnsupportedCheck as exc:
                self.add(
                    "warning",
                    table.name,
                    f"CHECK constraint {check.name or ''} was not understood ({exc}): {check.sql}",
                    suggestion="Add a generator rule for its columns that satisfies it.",
                )
                continue
            parsed.append((check.name or check.sql, node))
            hints.add(node)
        return parsed, hints

    def foreign_keys(
        self, table: Table, selected: set[str], deferred: list[ForeignKey], rule: Any
    ) -> tuple[list[ForeignKey], list[ForeignKey]]:
        active: list[ForeignKey] = []
        empty: list[ForeignKey] = []
        ruled = {
            name
            for name, own in (rule.columns.items() if rule else ())
            if own.generator not in {None, "reference"}
        }
        for fk in table.foreign_keys:
            nullable = fk_is_nullable(table, fk)
            label = ", ".join(fk.columns)
            if ruled & set(fk.columns):
                self.add(
                    "warning",
                    table.name,
                    f"({label}) uses your rule instead of a generated reference to "
                    f"{fk.ref_table}; its integrity is not guaranteed.",
                )
                continue
            if fk.ref_table not in selected:
                if nullable:
                    self.add(
                        "info", table.name, f"({label}) stays NULL: {fk.ref_table} is not selected."
                    )
                    empty.append(fk)
                else:
                    self.add(
                        "error",
                        table.name,
                        f"({label}) must reference {fk.ref_table}, which is not part of this run.",
                        suggestion=f"Include '{fk.ref_table}' in the run.",
                    )
                continue
            if fk in deferred and not self.can_defer(table, fk, nullable, label):
                if nullable:
                    empty.append(fk)
                continue
            if fk.ref_table == table.name and not nullable:
                target = [table.column(c) for c in fk.ref_columns]
                if any(c.auto for c in target):
                    self.add(
                        "error",
                        table.name,
                        f"({label}) is a mandatory reference to a database-generated key of the "
                        "same table, so the first row can never be inserted.",
                        suggestion="Make the column nullable, or exclude the table.",
                    )
                    continue
            active.append(fk)
        # Widest first: narrower keys that share columns then follow the choice already made.
        active.sort(key=lambda fk: (-len(fk.columns), fk.columns))
        return active, empty

    def can_defer(self, table: Table, fk: ForeignKey, nullable: bool, label: str) -> bool:
        target = self.schema.tables[fk.ref_table]
        predictable = all(
            target.column(c).auto
            or (
                target.primary_key == (c,)
                and target.column(c).kind in {Kind.INTEGER, Kind.UUID}
                and not self._has_rule(fk.ref_table, c)
            )
            for c in fk.ref_columns
        )
        if nullable:
            if not predictable or not table.primary_key:
                self.add(
                    "warning",
                    table.name,
                    f"({label}) closes a circular reference to {fk.ref_table} and stays NULL, "
                    "because its key values are not known in advance.",
                )
                return False
            self.add(
                "info",
                table.name,
                f"({label}) closes a circular reference to {fk.ref_table}: "
                "rows are inserted first and linked afterwards.",
            )
            return True
        auto = any(target.column(c).auto for c in fk.ref_columns)
        if fk.deferrable and predictable and not auto:
            self.add(
                "info",
                table.name,
                f"({label}) closes a circular reference to {fk.ref_table}: "
                "the constraint is DEFERRABLE and is checked at commit.",
            )
            return True
        self.add(
            "error",
            table.name,
            f"({label}) closes a mandatory circular reference to {fk.ref_table}.",
            suggestion="Make one reference of the cycle nullable, or declare it DEFERRABLE "
            "with application-assigned keys.",
        )
        return False

    def _has_rule(self, table: str, column: str) -> bool:
        rule = self.config.tables.get(table)
        return bool(rule and column in rule.columns and rule.columns[column].generator)

    # -- one column ----------------------------------------------------------
    def column(
        self,
        table: Table,
        column: Column,
        plan: TablePlan,
        fk_columns: set[str],
        empty_columns: set[str],
        unique_columns: set[str],
    ) -> ColumnPlan:
        rule = self.config.tables.get(table.name)
        own = rule.columns.get(column.name) if rule else None
        hints = plan.hints.columns.get(column.name) or plan.hints.get(column.name)
        unique = column.name in unique_columns
        in_unique = any(column.name in k.columns for k in table.all_unique_keys)

        def finish(role: str, generator: str | None = None, **extra: Any) -> ColumnPlan:
            return ColumnPlan(column, role, generator, **extra)

        if column.generated:
            if own and own.generator:
                self.add(
                    "error",
                    table.name,
                    "is computed by the database and cannot be set.",
                    column=column.name,
                )
            return finish("omitted", source="computed by the database")
        if own and own.generator == "default":
            if not (column.has_default or column.nullable or column.auto):
                self.add("error", table.name, "has no database default.", column=column.name)
            return finish("omitted", source="database default")

        nulls = own.null_probability if own else None
        if nulls and not column.nullable:
            self.add(
                "error", table.name, "is NOT NULL, but null_probability is set.", column=column.name
            )
            nulls = 0.0

        def null_rate() -> float:
            if nulls is not None:
                return nulls
            if not column.nullable or in_unique:
                return 0.0
            return self.config.generation.null_probability

        if own and own.generator == "reference":
            self.distribution(table, column, own.params, column.name in fk_columns)
            return finish(
                "foreign_key", params=own.params, source="config", null_probability=null_rate()
            )
        if own and own.generator:
            return finish(
                "generator",
                own.generator,
                params=own.params,
                source="config",
                null_probability=nulls or 0.0,
            )
        if column.name in fk_columns:
            return finish("foreign_key", source="reference", null_probability=null_rate())
        if column.name in empty_columns:
            return finish("generator", "null", source="reference not available")
        if column.auto:
            return finish("identity", source="database-generated key")
        if hints.derived is not None:
            return finish("derived", source="check", derived=hints.derived)

        choice = infer(table, column, hints, unique=unique, count=plan.count)
        if choice.generator == "unsupported":
            if column.nullable or column.has_default:
                outcome = "the database default" if column.has_default else "NULL"
                self.add(
                    "warning",
                    table.name,
                    f"type {column.type_name} is not supported; {outcome} is used.",
                    column=column.name,
                    suggestion="Add a generator rule for the column.",
                )
                return finish("omitted", source="unsupported type")
            self.add(
                "error",
                table.name,
                f"type {column.type_name} is not supported and the column is mandatory.",
                column=column.name,
                suggestion="Add a generator rule for the column, for example 'constant'.",
            )
            return finish("omitted", source="unsupported type")
        if choice.source == "type" and column.has_default and not in_unique:
            return finish("omitted", source="database default")
        return finish(
            "generator",
            choice.generator,
            params=choice.params,
            source=choice.source,
            null_probability=null_rate(),
        )

    def distribution(
        self, table: Table, column: Column, params: dict[str, Any], is_reference: bool
    ) -> None:
        where = f"{table.name}.{column.name}"
        if not is_reference:
            raise ConfigError(f"{where}: 'reference' needs a foreign key that is generated.")
        if set(params) - {"distribution"} or params.get("distribution", "uniform") not in (
            DISTRIBUTIONS
        ):
            raise ConfigError(
                f"{where}: 'reference' accepts only 'distribution'.",
                suggestion=f"Use one of: {', '.join(DISTRIBUTIONS)}.",
            )

    # -- whole-table checks --------------------------------------------------
    def capacity(self, plan: TablePlan, plans: dict[str, TablePlan]) -> None:
        """Check unique keys made only of references against the number of parents."""
        if plan.use_existing or plan.count == 0:
            return
        rule = self.config.tables.get(plan.table.name)
        explicit = bool(rule and rule.count is not None)
        for fk in plan.foreign_keys:
            parent = plans[fk.ref_table]
            if parent.count == 0 and not parent.use_existing and not fk_is_nullable(plan.table, fk):
                self.add(
                    "error",
                    plan.table.name,
                    f"needs rows in {fk.ref_table}, which has a count of 0.",
                    suggestion=f"Give '{fk.ref_table}' a count, or set 'use_existing: true'.",
                )
        for key in plan.table.all_unique_keys:
            limit, covered = 1, set[str]()
            for fk in plan.foreign_keys:
                if set(fk.columns) <= set(key.columns) and not covered & set(fk.columns):
                    if plans[fk.ref_table].use_existing:
                        break
                    limit *= plans[fk.ref_table].count
                    covered |= set(fk.columns)
            if covered != set(key.columns) or limit == 0 or plan.count <= limit:
                continue
            label = ", ".join(key.columns)
            if explicit:
                self.add(
                    "error",
                    plan.table.name,
                    f"({label}) is unique and allows at most {limit} rows; {plan.count} requested.",
                    suggestion="Lower the count, or generate more rows in the referenced tables.",
                )
            else:
                self.add(
                    "info",
                    plan.table.name,
                    f"count lowered from {plan.count} to {limit}: ({label}) is unique.",
                )
                plan.count = limit

    def trial_build(self, plan: TablePlan) -> None:
        """Build every generator once so that bad parameters surface in the plan."""
        gen = self.config.generation
        pools = Pools(gen.seed, gen.locale)
        for item in plan.columns.values():
            if item.role != "generator" or item.generator is None:
                continue
            ctx = ColumnContext(
                table=plan.table.name,
                column=item.column,
                rng=stream(gen.seed, "trial"),
                pools=pools,
                seed=gen.seed,
                count=plan.count,
                start=gen.start,
                end=gen.end,
                hints=plan.hints.get(item.column.name),
            )
            if item.generator == "from_parent":
                self.parent_column(plan, item)
            self.registry.build(item.generator, ctx, item.params)

    def parent_column(self, plan: TablePlan, item: ColumnPlan) -> None:
        wanted, via = item.params.get("column"), item.params.get("via")
        for fk in plan.foreign_keys:
            if (via is None or via in fk.columns) and fk not in plan.deferred:
                parent = self.schema.tables[fk.ref_table]
                if fk.ref_table != plan.table.name and parent.has_column(str(wanted)):
                    return
        raise ConfigError(
            f"{plan.table.name}.{item.column.name}: no referenced table has a column '{wanted}'.",
            suggestion="Set 'via' to the foreign key column that leads to the right table.",
        )


def build_plan(schema: DatabaseSchema, config: Config, registry: Registry | None = None) -> Plan:
    return _Planner(schema, config, registry or default_registry).build()
