"""Independent verification of generated rows.

The validator shares no state with the engine: it recomputes every rule from the
schema, so a bug in generation cannot hide itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .checks import Node, UnsupportedCheck, evaluate, parse_check
from .engine import Batch, Row
from .model import DatabaseSchema, ForeignKey, Kind


@dataclass
class CheckResult:
    table: str
    rule: str
    violations: int
    #: False when the rule could not be evaluated. That is never reported as a pass.
    checked: bool = True
    example: str | None = None

    @property
    def passed(self) -> bool:
        return self.checked and self.violations == 0


@dataclass
class Report:
    results: list[CheckResult] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(r.violations for r in self.results)

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if r.violations]

    @property
    def unchecked(self) -> list[CheckResult]:
        return [r for r in self.results if not r.checked]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "row_counts": self.counts,
            "checks": [
                {
                    "table": r.table,
                    "rule": r.rule,
                    "status": "not checked" if not r.checked else "pass" if r.passed else "fail",
                    "violations": r.violations,
                }
                for r in self.results
            ],
        }


class DatasetValidator:
    def __init__(
        self,
        schema: DatabaseSchema,
        expected: Mapping[str, int],
        existing: Mapping[str, list[Row]] | None = None,
    ) -> None:
        self.schema = schema
        self.expected = dict(expected)
        self.counts = dict.fromkeys(self.expected, 0)
        self.results: dict[tuple[str, str], CheckResult] = {}
        self.unique: dict[tuple[str, tuple[str, ...]], set[tuple[Any, ...]]] = {}
        self.keys: dict[tuple[str, tuple[str, ...]], set[tuple[Any, ...]]] = {}
        self.used: list[tuple[str, ForeignKey, set[tuple[Any, ...]]]] = []
        self.checks: dict[str, list[tuple[str, Node]]] = {}
        existing = existing or {}
        for name in self.expected:
            table = schema.tables[name]
            self.checks[name] = []
            for check in table.checks:
                rule = f"check {check.name or check.sql}"
                try:
                    self.checks[name].append(
                        (rule, parse_check(check.sql, [c.name for c in table.columns]))
                    )
                    self._result(name, rule)
                except UnsupportedCheck:
                    self._result(name, rule).checked = False
            for key in table.all_unique_keys:
                self.unique[name, key.columns] = set()
            for fk in table.foreign_keys:
                self.used.append((name, fk, set()))
                self.keys.setdefault((fk.ref_table, fk.ref_columns), set())
        for (table_name, columns), values in self.keys.items():
            for row in existing.get(table_name, []):
                values.add(tuple(row.get(c) for c in columns))

    def _result(self, table: str, rule: str) -> CheckResult:
        return self.results.setdefault((table, rule), CheckResult(table, rule, 0))

    def _fail(self, table: str, rule: str, example: str, amount: int = 1) -> None:
        result = self._result(table, rule)
        result.violations += amount
        result.example = result.example or example

    def consume(self, batch: Batch) -> None:
        name = batch.table
        table = self.schema.tables[name]
        self.counts[name] += len(batch.rows)
        required = [c.name for c in table.columns if not c.nullable]
        limited = [c for c in table.columns if c.kind is Kind.STRING and c.length is not None]
        for rule in (["not null"] if required else []) + (["length"] if limited else []):
            self._result(name, rule)
        uniques = [(cols, seen) for (t, cols), seen in self.unique.items() if t == name]
        targets = [(cols, seen) for (t, cols), seen in self.keys.items() if t == name]
        references = [(fk, seen) for t, fk, seen in self.used if t == name]
        for row in batch.rows:
            for column in required:
                if column in row and row[column] is None:
                    self._fail(name, "not null", column)
            for col in limited:
                value = row.get(col.name)
                if isinstance(value, str) and len(value) > (col.length or 0):
                    self._fail(name, "length", f"{col.name}={value!r}")
            for rule, node in self.checks[name]:
                if evaluate(node, row) is False:
                    self._fail(name, rule, repr(row))
            for columns, seen in uniques:
                key = tuple(row.get(c) for c in columns)
                if None in key:
                    continue
                if key in seen:
                    self._fail(name, f"unique ({', '.join(columns)})", repr(key))
                seen.add(key)
            for columns, seen in targets:
                seen.add(tuple(row.get(c) for c in columns))
            for fk, seen in references:
                key = tuple(row.get(c) for c in fk.columns)
                if None not in key:
                    seen.add(key)

    def finish(self) -> Report:
        for name, columns in self.unique:
            self._result(name, f"unique ({', '.join(columns)})")
        for name, fk, used in self.used:
            rule = f"reference ({', '.join(fk.columns)}) -> {fk.ref_table}"
            self._result(name, rule)
            missing = used - self.keys[fk.ref_table, fk.ref_columns]
            if missing:
                self._fail(name, rule, repr(next(iter(missing))), len(missing))
        for name, expected in self.expected.items():
            self._result(name, "row count")
            if self.counts[name] != expected:
                self._fail(name, "row count", f"{self.counts[name]} instead of {expected}")
        ordered = sorted(self.results.values(), key=lambda r: list(self.expected).index(r.table))
        return Report(ordered, dict(self.counts))
