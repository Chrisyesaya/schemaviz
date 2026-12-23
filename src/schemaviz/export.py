"""Write datasets to JSON, CSV or SQL files."""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime, time
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from types import TracebackType
from typing import IO, Any

import sqlalchemy as sa

from .core.engine import Batch, Row
from .core.model import DatabaseSchema
from .core.planner import Plan
from .core.validate import Report
from .errors import ConfigError
from .linking import Links

FORMATS = ("json", "csv", "sql")
MANIFEST = "manifest.json"
_ROWS_PER_INSERT = 500


def plain(value: Any) -> Any:
    """A JSON-compatible form that loses no precision."""
    if isinstance(value, (Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(value).decode()
    return value


def literal(value: Any, dialect: str) -> str:
    """A SQL literal. Text is escaped for the dialect, never concatenated raw."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE") if dialect == "postgresql" else str(int(value))
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a non-finite number has no portable SQL literal")
        return repr(value)
    if isinstance(value, (bytes, bytearray)):
        digits = bytes(value).hex()
        return {"postgresql": f"'\\x{digits}'", "mssql": f"0x{digits}"}.get(dialect, f"X'{digits}'")
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, datetime):
        if dialect in {"mysql", "mariadb"}:
            value = value.replace(tzinfo=None)
        value = value.isoformat(sep="T" if dialect == "mssql" else " ")
    elif isinstance(value, (date, time)):
        value = value.isoformat()
    text = str(value).replace("\x00", "").replace("'", "''")
    if dialect in {"mysql", "mariadb"}:
        text = text.replace("\\", "\\\\")
    return f"N'{text}'" if dialect == "mssql" else f"'{text}'"


def fingerprint(schema: DatabaseSchema) -> str:
    """Identifies the schema structure, so that a changed schema is noticed."""
    data = json.dumps([asdict(t) for t in schema.tables.values()], sort_keys=True, default=str)
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def dataset_metadata(plan: Plan) -> dict[str, Any]:
    from . import __version__

    settings = plan.config.model_dump(mode="json", include={"generation", "tables", "exclude"})
    return {
        "synthetic": True,
        "schemaviz_version": __version__,
        "faker_version": version("faker"),
        "seed": plan.config.generation.seed,
        "locale": plan.config.generation.locale,
        "dialect": plan.schema.dialect,
        "schema_fingerprint": fingerprint(plan.schema),
        "config_fingerprint": hashlib.sha256(
            json.dumps(settings, sort_keys=True).encode()
        ).hexdigest()[:16],
        "row_counts": {n: t.count for n, t in plan.tables.items() if not t.use_existing},
    }


def _file_name(table: str, suffix: str) -> str:
    safe = re.sub(r"[^\w.-]", "_", table).strip(".") or "table"
    if safe != table:
        safe += "-" + hashlib.sha256(table.encode()).hexdigest()[:6]
    return f"{safe}.{suffix}"


class Exporter:
    """Streams batches to files. Nothing appears under its final name until it is complete."""

    def __init__(
        self, directory: Path, plan: Plan, format_: str, *, overwrite: bool = False
    ) -> None:
        if format_ not in FORMATS:
            raise ConfigError(
                f"Unknown format '{format_}'.", suggestion=f"Use {', '.join(FORMATS)}."
            )
        self.directory = directory
        self.plan = plan
        self.format = format_
        names = [n for n in plan.order if not plan.tables[n].use_existing]
        self.names = ["data.sql"] if format_ == "sql" else [_file_name(n, format_) for n in names]
        taken = [n for n in [*self.names, MANIFEST] if (directory / n).exists()]
        if taken and not overwrite:
            raise ConfigError(
                f"{directory} already contains {', '.join(taken[:3])}.",
                suggestion="Choose another --out directory, or pass --overwrite.",
            )
        directory.mkdir(parents=True, exist_ok=True)
        self._files: dict[str, IO[str]] = {}
        self._counts: dict[str, int] = {}
        self._sql = _SqlScript(plan, self._open("data.sql").write) if format_ == "sql" else None
        if format_ != "sql":
            for name in names:  # empty tables get a file too
                self._start_table(name)

    def _open(self, name: str) -> IO[str]:
        handle = (self.directory / f"{name}.partial").open("w", encoding="utf-8", newline="")
        self._files[name] = handle
        return handle

    def _columns(self, table: str) -> list[str]:
        return [n for n, c in self.plan.tables[table].columns.items() if c.role != "omitted"]

    def _start_table(self, table: str) -> None:
        handle = self._open(_file_name(table, self.format))
        if self.format == "csv":
            csv.writer(handle, lineterminator="\n").writerow(self._columns(table))
        else:
            handle.write("[")

    def write(self, batch: Batch) -> None:
        if self._sql:
            self._sql.write(batch)
            return
        handle = self._files[_file_name(batch.table, self.format)]
        if self.format == "csv":
            writer = csv.writer(handle, lineterminator="\n")
            for row in batch.rows:
                writer.writerow([_csv_value(v) for v in row.values()])
            return
        for row in batch.rows:
            first = not self._counts.get(batch.table)
            self._counts[batch.table] = 1
            handle.write("\n  " if first else ",\n  ")
            handle.write(json.dumps({k: plain(v) for k, v in row.items()}, ensure_ascii=False))

    def finish(self, report: Report) -> list[Path]:
        if self._sql:
            self._sql.finish()
        manifest = dataset_metadata(self.plan)
        manifest["format"] = self.format
        manifest["files"] = {}
        for name, handle in self._files.items():
            if self.format == "json":
                handle.write("\n]\n")
            handle.close()
            digest = hashlib.sha256((self.directory / f"{name}.partial").read_bytes()).hexdigest()
            manifest["files"][name] = {"sha256": digest}
        manifest["validation"] = report.as_dict()
        with self._open(MANIFEST) as handle:
            handle.write(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        for name in self._files:
            os.replace(self.directory / f"{name}.partial", self.directory / name)
        return [self.directory / name for name in self._files]

    def abort(self) -> None:
        for name, handle in self._files.items():
            handle.close()
            (self.directory / f"{name}.partial").unlink(missing_ok=True)

    def __enter__(self) -> Exporter:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if kind is not None:
            self.abort()


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return plain(value)


class _SqlScript:
    """A script that loads into empty tables of the inspected database."""

    def __init__(self, plan: Plan, out: Callable[[str], Any]) -> None:
        self.plan = plan
        self.out = out
        self.dialect = plan.schema.dialect
        backend = {"mariadb": "mysql"}.get(self.dialect, self.dialect)
        self.quote = (
            sa.engine.make_url(f"{backend}://").get_dialect()().identifier_preparer.quote_identifier
        )
        self.links = Links(plan)
        self.updates: list[str] = []
        self.open_identity: str | None = None
        seed = plan.config.generation.seed
        out(f"-- Synthetic data generated by SchemaViz (seed {seed}, {self.dialect}).\n")
        out("-- Keys are explicit, so load it into empty tables.\n")
        start = {
            "mssql": "SET XACT_ABORT ON;\nBEGIN TRANSACTION;\n",
            "sqlite": "PRAGMA foreign_keys = ON;\nBEGIN;\n",
        }
        out(start.get(self.dialect, "BEGIN;\n"))
        if self.links.needs_deferral():
            out(
                "PRAGMA defer_foreign_keys = ON;\n"
                if self.dialect == "sqlite"
                else "SET CONSTRAINTS ALL DEFERRED;\n"
            )

    def table(self, name: str) -> str:
        schema = self.plan.schema.name if self.dialect != "sqlite" else None
        return f"{self.quote(schema)}.{self.quote(name)}" if schema else self.quote(name)

    def write(self, batch: Batch) -> None:
        name = batch.table
        table = self.plan.tables[name].table
        identity = self.links.identity(name)
        late = self.links.late_columns(name, explicit_keys=True)
        if self.dialect == "mssql" and self.open_identity != name:
            self._close_identity()
            if identity:
                self.out(f"SET IDENTITY_INSERT {self.table(name)} ON;\n")
                self.open_identity = name
        columns = list(batch.rows[0])
        head = f"INSERT INTO {self.table(name)} ({', '.join(self.quote(c) for c in columns)})"
        if identity and self.dialect == "postgresql":
            head += " OVERRIDING SYSTEM VALUE"
        for start in range(0, len(batch.rows), _ROWS_PER_INSERT):
            lines = []
            for row in batch.rows[start : start + _ROWS_PER_INSERT]:
                values = [None if c in late else row[c] for c in columns]
                lines.append(f"({', '.join(literal(v, self.dialect) for v in values)})")
                if any(row[c] is not None for c in late):
                    self.updates.append(self._update(name, row, late, table.primary_key))
            self.out(f"{head} VALUES\n" + ",\n".join(lines) + ";\n")

    def _update(self, name: str, row: Row, late: list[str], key: tuple[str, ...]) -> str:
        values = ", ".join(f"{self.quote(c)} = {literal(row[c], self.dialect)}" for c in late)
        where = " AND ".join(f"{self.quote(c)} = {literal(row[c], self.dialect)}" for c in key)
        return f"UPDATE {self.table(name)} SET {values} WHERE {where};\n"  # noqa: S608 - quoted

    def _close_identity(self) -> None:
        if self.open_identity:
            self.out(f"SET IDENTITY_INSERT {self.table(self.open_identity)} OFF;\n")
            self.open_identity = None

    def finish(self) -> None:
        self._close_identity()
        for statement in self.updates:
            self.out(statement)
        if self.dialect == "postgresql":
            # Explicit keys leave sequences behind; the next insert of the application would fail.
            for name in self.plan.order:
                identity = self.links.identity(name)
                if identity and self.plan.tables[name].count:
                    table, column = self.table(name), self.quote(identity)
                    sequence = (
                        f"pg_get_serial_sequence({literal(table, self.dialect)}, "
                        f"{literal(identity, self.dialect)})"
                    )
                    highest = f"(SELECT max({column}) FROM {table})"  # noqa: S608 - quoted
                    self.out(f"SELECT setval({sequence}, {highest});\n")
        self.out("COMMIT;\n")


__all__ = ["FORMATS", "MANIFEST", "Exporter", "dataset_metadata", "literal", "plain"]
