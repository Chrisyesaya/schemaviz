"""Generate rows batch by batch from a plan."""

from __future__ import annotations

import random
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import InvalidOperation
from typing import Any

from ..errors import GenerationError
from .checks import evaluate
from .generators import ColumnContext, RowContext, Values, coerce
from .graph import fk_is_nullable
from .model import ForeignKey, Kind, UniqueKey
from .planner import ColumnPlan, Plan, TablePlan
from .pools import Pools
from .rng import Permutation, stream

MAX_ATTEMPTS = 200
_MAX_STREAM = 2**60
#: Databases whose default collation ignores case and accents in unique keys.
_LOOSE_COLLATION = {"mysql", "mariadb", "mssql"}

Row = dict[str, Any]


@dataclass
class Batch:
    table: str
    rows: list[Row]


@dataclass
class _Parent:
    """The columns of a generated (or existing) table that children need."""

    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    created: list[datetime | None] = field(default_factory=list)
    indexes: dict[tuple[str, ...], dict[tuple[Any, ...], list[int]]] = field(default_factory=dict)

    def pick(self, row: int, columns: Sequence[str]) -> tuple[Any, ...]:
        values = self.rows[row]
        return tuple(values[self.columns.index(c)] for c in columns)

    def add(self, values: tuple[Any, ...], created: datetime | None) -> None:
        self.rows.append(values)
        self.created.append(created)
        for columns, index in self.indexes.items():
            index.setdefault(self.pick(-1, columns), []).append(len(self.rows) - 1)

    def matching(self, columns: tuple[str, ...], wanted: tuple[Any, ...]) -> list[int]:
        if columns not in self.indexes:
            index: dict[tuple[Any, ...], list[int]] = {}
            for i in range(len(self.rows)):
                index.setdefault(self.pick(i, columns), []).append(i)
            self.indexes[columns] = index
        return self.indexes[columns].get(wanted, [])


@dataclass
class _Reference:
    fk: ForeignKey
    parent: _Parent | None
    rng: random.Random
    null_probability: float
    #: Columns that a wider reference of the same row may already have set.
    shared: tuple[str, ...]
    kind: str  # "normal", "self" or "deferred"
    distribution: str = "uniform"
    drawn: int = 0
    shuffle: Permutation | None = None

    def draw(self, size: int) -> int:
        """Choose one of ``size`` parents."""
        if self.distribution == "skewed":
            # Spread the popular parents over the table instead of favoring the first rows.
            if self.shuffle is None or self.shuffle.size != size:
                self.shuffle = Permutation(size, self.rng.getrandbits(63))
            return self.shuffle[int(size * self.rng.random() ** 3)]
        if self.distribution == "even":
            if self.shuffle is None or self.shuffle.size != size:
                self.shuffle = Permutation(size, self.rng.getrandbits(63))
            self.drawn += 1
            return self.shuffle[self.drawn % size]
        return self.rng.randrange(size)


@dataclass
class _Stream:
    """Enumerates unique combinations over reference and column units."""

    key: UniqueKey
    permutation: Permutation
    units: list[tuple[ForeignKey | str, int]]
    position: int = 0


def fold(value: Any) -> Any:
    """What a case- and accent-insensitive collation considers equal."""
    if not isinstance(value, str):
        return value
    text = unicodedata.normalize("NFKD", value)
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().rstrip()


def make_unique(value: str, token: str, limit: int | None) -> str:
    """Work a token into text while keeping its shape and length."""
    head, at, tail = value.partition("@")
    if limit is not None and len(value) + len(token) > limit:
        head = head[: max(0, limit - len(token) - len(at) - len(tail))]
    separator = "" if at or (limit is not None and limit < 12) else " "
    if separator and limit is not None and len(head) + 1 + len(token) > limit:
        head = head[: max(0, limit - 1 - len(token))]
    return f"{head}{separator}{token}{at}{tail}" if head else f"{token}{at}{tail}"


class Engine:
    """Runs a plan. Holds parent keys in memory, never whole tables.

    ``existing`` maps a table to rows already stored in the database, for tables that
    use ``use_existing``. ``offsets`` maps (table, column) to the highest integer key in
    use, so that application-assigned keys continue after it.
    """

    def __init__(
        self,
        plan: Plan,
        *,
        existing: Mapping[str, list[Row]] | None = None,
        offsets: Mapping[tuple[str, str], int] | None = None,
    ) -> None:
        plan.raise_for_errors()
        self.plan = plan
        self.gen = plan.config.generation
        self.pools = Pools(self.gen.seed, self.gen.locale)
        self.offsets = dict(offsets or {})
        self.loose = plan.schema.dialect in _LOOSE_COLLATION
        self.parents: dict[str, _Parent] = {}
        for name, columns in self._needed_columns().items():
            self.parents[name] = _Parent(columns)
            if plan.tables[name].use_existing:
                rows = (existing or {}).get(name, [])
                self.parents[name].rows = [tuple(r[c] for c in columns) for r in rows]
                self.parents[name].created = [None] * len(rows)

    def _needed_columns(self) -> dict[str, tuple[str, ...]]:
        needed: dict[str, dict[str, None]] = {}
        for item in self.plan.tables.values():
            copied = {
                str(c.params["column"])
                for c in item.columns.values()
                if c.generator == "from_parent" and "column" in c.params
            }
            for fk in item.foreign_keys:
                bucket = needed.setdefault(fk.ref_table, {})
                bucket.update(dict.fromkeys(fk.ref_columns))
                parent = self.plan.schema.tables[fk.ref_table]
                bucket.update(dict.fromkeys(sorted(c for c in copied if parent.has_column(c))))
        return {name: tuple(columns) for name, columns in needed.items()}

    def batches(self) -> Iterator[Batch]:
        for name in self.plan.order:
            item = self.plan.tables[name]
            if not item.use_existing:
                yield from _TableRun(self, item).run()

    def predict(self, table: str, column: str, index: int) -> Any:
        """The key that row ``index`` of a table not generated yet will receive."""
        col = self.plan.schema.tables[table].column(column)
        if col.kind is Kind.UUID:
            ctx = self.context(self.plan.tables[table], self.plan.tables[table].columns[column])
            row = RowContext(index, ctx.rng, self.pools, self.gen.start)
            return self.plan.registry.build("uuid", ctx, {}).fn(row)
        return index + 1 + self.offsets.get((table, column), 0)

    def context(self, item: TablePlan, column: ColumnPlan) -> ColumnContext:
        name = column.column.name
        return ColumnContext(
            table=item.table.name,
            column=column.column,
            rng=stream(self.gen.seed, item.table.name, name),
            pools=self.pools,
            seed=self.gen.seed,
            count=item.count,
            start=self.gen.start,
            end=self.gen.end,
            hints=item.hints.get(name),
            unique=any(k.columns == (name,) for k in item.table.all_unique_keys),
        )


class _TableRun:
    def __init__(self, engine: Engine, item: TablePlan) -> None:
        self.engine = engine
        self.item = item
        self.table = item.table
        self.seed = engine.gen.seed
        self.output = [name for name, c in item.columns.items() if c.role != "omitted"]
        self.values: dict[str, Values] = {}
        for name, column in item.columns.items():
            if column.role == "generator" and column.generator:
                self.values[name] = engine.plan.registry.build(
                    column.generator, engine.context(item, column), column.params
                )
        self.references = self._references()
        self.streams = self._streams()
        streamed = {u for s in self.streams for u, _ in s.units if isinstance(u, str)}
        #: Creation times first, because later columns depend on them.
        self.steps = sorted(
            (
                c
                for c in item.columns.values()
                if c.role == "generator" and c.column.name not in streamed
            ),
            key=lambda c: c.generator != "created_at",
        )
        self.null_rng = {
            c.column.name: stream(self.seed, self.table.name, c.column.name, "null")
            for c in self.steps
        }
        self.derived = [c for c in item.columns.values() if c.role == "derived"]
        self.keys = [k for k in self.table.all_unique_keys if not self._always_unique(k)]
        self.seen: dict[UniqueKey, set[tuple[Any, ...]]] = {k: set() for k in self.keys}
        self.row_rng = stream(self.seed, self.table.name, "row")
        self.own = engine.parents.get(self.table.name)

    # -- preparation ---------------------------------------------------------
    def _always_unique(self, key: UniqueKey) -> bool:
        for name in key.columns:
            column = self.item.columns[name]
            if column.role == "identity" or column.generator in {"sequence", "uuid"}:
                return column.column.length is None or column.column.length >= 32
            if column.role == "omitted":
                return True  # the database assigns it; nothing to compare here
        return False

    def _references(self) -> list[_Reference]:
        result: list[_Reference] = []
        seen: set[str] = set()
        for fk in self.item.foreign_keys:
            kind = "normal"
            if fk in self.item.deferred:
                kind = "deferred"
            elif fk.ref_table == self.table.name:
                kind = "self"
            nullable = fk_is_nullable(self.table, fk)
            rate = max(self.item.columns[c].null_probability for c in fk.columns)
            result.append(
                _Reference(
                    fk=fk,
                    parent=None if kind == "deferred" else self.engine.parents[fk.ref_table],
                    rng=stream(self.seed, self.table.name, "fk", *fk.columns, fk.ref_table),
                    null_probability=rate if nullable else 0.0,
                    shared=tuple(c for c in fk.columns if c in seen),
                    kind=kind,
                    distribution=next(
                        (
                            str(self.item.columns[c].params["distribution"])
                            for c in fk.columns
                            if "distribution" in self.item.columns[c].params
                        ),
                        "uniform",
                    ),
                )
            )
            seen |= set(fk.columns)
        return result

    def _streams(self) -> list[_Stream]:
        usage = Counter(c for r in self.references for c in r.fk.columns)
        candidates: list[tuple[int, UniqueKey, list[tuple[ForeignKey | str, int]]]] = []
        for key in self.table.all_unique_keys:
            units: list[tuple[ForeignKey | str, int]] = []
            covered: set[str] = set()
            for ref in self.references:
                columns = set(ref.fk.columns)
                if not columns <= set(key.columns) or covered & columns:
                    continue
                if ref.kind != "normal" or ref.parent is None or ref.null_probability:
                    continue
                if any(usage[c] > 1 for c in columns):
                    continue
                units.append((ref.fk, len(ref.parent.rows)))
                covered |= columns
            for name in key.columns:
                size = self.values[name].size if name in self.values else None
                if name in covered or name in usage or size is None:
                    continue
                if self.item.columns[name].null_probability == 0:
                    units.append((name, size))
                    covered.add(name)
            total = 1
            for _, size in units:
                total *= size
            if covered == set(key.columns) and 0 < total < _MAX_STREAM:
                candidates.append((total, key, units))
        # The tightest key gets the guarantee when several share columns.
        candidates.sort(key=lambda c: (c[0], c[1].columns))
        chosen: list[_Stream] = []
        taken: set[str] = set()
        for total, key, units in candidates:
            if taken & set(key.columns):
                continue
            taken |= set(key.columns)
            if total < self.item.count:
                raise GenerationError(
                    f"{self.table.name}: ({', '.join(key.columns)}) must be unique but only "
                    f"{total} different values are possible; {self.item.count} rows requested.",
                    suggestion="Lower the count, widen the range or choices, or add parent rows.",
                )
            seed = stream(self.seed, self.table.name, "unique", *key.columns).getrandbits(63)
            chosen.append(_Stream(key, Permutation(total, seed), units))
        return chosen

    # -- rows ----------------------------------------------------------------
    def run(self) -> Iterator[Batch]:
        size = self.engine.gen.batch_size
        rows: list[Row] = []
        for index in range(self.item.count):
            rows.append(self._row(index))
            if len(rows) == size:
                yield Batch(self.table.name, rows)
                rows = []
        if rows:
            yield Batch(self.table.name, rows)

    def _row(self, index: int) -> Row:
        failures: Counter[str] = Counter()
        repeated: UniqueKey | None = None
        for attempt in range(MAX_ATTEMPTS):
            built = self._attempt(index, attempt, repeated)
            if isinstance(built, str):
                failures[built] += 1
                continue
            ctx, row = built
            broken = next((n for n, node in self.item.checks if evaluate(node, row) is False), None)
            if broken is not None:
                failures[f"CHECK constraint {broken}"] += 1
                continue
            keys: list[tuple[UniqueKey, tuple[Any, ...]]] = []
            repeated = None
            for key in self.keys:
                value = tuple(
                    fold(row.get(c)) if self.engine.loose else row.get(c) for c in key.columns
                )
                if None in value:
                    continue
                if value in self.seen[key]:
                    repeated = key
                    break
                keys.append((key, value))
            if repeated is not None:
                failures[f"unique key ({', '.join(repeated.columns)})"] += 1
                continue
            for key, value in keys:
                self.seen[key].add(value)
            if self.own is not None:
                self.own.add(tuple(row.get(c) for c in self.own.columns), ctx.created or ctx.floor)
            return {name: row.get(name) for name in self.output}
        reason, _ = failures.most_common(1)[0]
        raise GenerationError(
            f"{self.table.name}: no valid value found for row {index + 1} after {MAX_ATTEMPTS} "
            f"attempts, mostly because of {reason}.",
            suggestion="Add a generator rule for the columns involved, or lower the count.",
        )

    def _attempt(
        self, index: int, attempt: int, repeated: UniqueKey | None
    ) -> tuple[RowContext, Row] | str:
        ctx = RowContext(index, self.row_rng, self.engine.pools, self.engine.gen.start)
        row = ctx.row
        fixed: dict[ForeignKey, int] = {}
        for item in self.streams:
            if item.position >= item.permutation.size:
                return f"unique key ({', '.join(item.key.columns)}) running out of combinations"
            code = item.permutation[item.position]
            item.position += 1
            for unit, size in item.units:
                code, digit = divmod(code, size)
                if isinstance(unit, ForeignKey):
                    fixed[unit] = digit
                else:
                    at = self.values[unit].at
                    if at is not None:
                        row[unit] = coerce(at(digit), self.item.columns[unit].column)
                        if self.item.columns[unit].generator == "country_code":
                            ctx.country_code = row[unit]

        own_key: list[ForeignKey] = []
        for ref in self.references:
            problem = self._reference(ref, ctx, fixed.get(ref.fk), own_key)
            if problem:
                return problem

        for column in self.steps:
            name = column.column.name
            if name in row:
                continue
            rate = column.null_probability
            if rate and self.null_rng[name].random() < rate:
                row[name] = None
                continue
            row[name] = self._coerce(self.values[name].fn(ctx), column)
        for name, column in self.item.columns.items():
            if column.role == "identity":
                row[name] = index + 1
            elif column.generator == "sequence" and column.source == "type":
                row[name] += self.engine.offsets.get((self.table.name, name), 0)
        for column in self.derived:
            row[column.column.name] = self._coerce(evaluate(column.derived, row), column)  # type: ignore[arg-type]
        if repeated is not None:
            self._separate(row, repeated, index, attempt)
        for fk in own_key:
            for source, target in zip(fk.columns, fk.ref_columns, strict=True):
                row[source] = row.get(target)
        return ctx, row

    def _coerce(self, value: Any, column: ColumnPlan) -> Any:
        try:
            result = coerce(value, column.column)
        except (TypeError, ValueError, InvalidOperation) as exc:
            raise GenerationError(
                f"{self.table.name}.{column.column.name}: generator "
                f"'{column.generator or 'derived'}' produced {value!r}, which does not fit "
                f"{column.column.type_name or column.column.kind.value}: {exc}",
                suggestion="Choose a generator that matches the column type.",
            ) from exc
        if result is None and not column.column.nullable:
            raise GenerationError(
                f"{self.table.name}.{column.column.name} is NOT NULL, but its generator "
                f"'{column.generator or 'derived'}' produced no value.",
                suggestion="Check the columns that the rule depends on.",
            )
        return result

    def _separate(self, row: Row, key: UniqueKey, index: int, attempt: int) -> None:
        """Append a row-specific token to the first free text column of a repeated key."""
        for name in key.columns:
            column = self.item.columns[name]
            value = row.get(name)
            if column.role != "generator" or not isinstance(value, str):
                continue
            if column.generator in {"choice", "pattern", "constant", "country_code"}:
                continue
            token = str(index + 1) + ("" if attempt < 3 else chr(97 + attempt % 26))
            limit = column.column.length
            hint = self.item.hints.get(name).max_length
            if hint is not None:
                limit = hint if limit is None else min(limit, hint)
            row[name] = make_unique(value, token, limit)
            return

    def _reference(
        self, ref: _Reference, ctx: RowContext, fixed: int | None, own_key: list[ForeignKey]
    ) -> str | None:
        """Fill the columns of one foreign key. Returns a reason when it cannot."""
        fk, row = ref.fk, ctx.row
        if ref.kind == "deferred":
            count = self.engine.plan.tables[fk.ref_table].count
            if count == 0 or (ref.null_probability and ref.rng.random() < ref.null_probability):
                return self._no_reference(ref, row)
            target = ref.draw(count)
            for source, column in zip(fk.columns, fk.ref_columns, strict=True):
                row[source] = self.engine.predict(fk.ref_table, column, target)
            return None

        parent = ref.parent
        if parent is None:  # pragma: no cover - only deferred references have no parent
            return "missing parent"
        shared = tuple(c for c in ref.shared if c in row)
        if fixed is not None:
            chosen = fixed
        else:
            can_be_null = any(c not in row and self.table.column(c).nullable for c in fk.columns)
            if can_be_null and ref.rng.random() < ref.null_probability:
                return self._no_reference(ref, row)
            if any(row[c] is None for c in shared):
                return self._no_reference(ref, row)
            if shared:
                targets = tuple(fk.ref_columns[fk.columns.index(c)] for c in shared)
                options = parent.matching(targets, tuple(row[c] for c in shared))
                if not options:
                    if can_be_null:
                        return self._no_reference(ref, row)
                    return f"reference ({', '.join(fk.columns)}) without a matching parent"
                chosen = ref.rng.choice(options)
            elif parent.rows:
                chosen = ref.draw(len(parent.rows))
            elif can_be_null:
                return self._no_reference(ref, row)
            elif ref.kind == "self":
                own_key.append(fk)  # the first row of a mandatory hierarchy is its own parent
                return None
            else:
                raise GenerationError(
                    f"{self.table.name} needs rows in {fk.ref_table}, but there are none.",
                    suggestion=f"Generate '{fk.ref_table}' in the same run.",
                )
        for source, value in zip(fk.columns, parent.pick(chosen, fk.ref_columns), strict=True):
            row[source] = value
        created = parent.created[chosen]
        if created is not None and created > ctx.floor and ref.kind != "self":
            ctx.floor = created
        ctx.parents[fk.columns] = dict(zip(parent.columns, parent.rows[chosen], strict=True))
        return None

    def _no_reference(self, ref: _Reference, row: Row) -> str | None:
        """Leave a reference empty. At least one of its columns is, or becomes, NULL."""
        free = [c for c in ref.fk.columns if c not in row]
        nullable = [c for c in free if self.table.column(c).nullable]
        for name in nullable:
            row[name] = None
        for name in free:
            if name not in nullable:
                # MATCH SIMPLE: one NULL disables the reference, the rest may hold any value.
                parent = ref.parent
                if parent is None or not parent.rows:
                    return f"reference ({', '.join(ref.fk.columns)}) without a parent"
                target = ref.fk.ref_columns[ref.fk.columns.index(name)]
                row[name] = parent.pick(ref.rng.randrange(len(parent.rows)), [target])[0]
        return None


__all__ = ["Batch", "Engine", "Row", "fold", "make_unique"]
