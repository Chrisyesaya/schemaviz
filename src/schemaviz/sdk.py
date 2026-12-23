"""The Python API. The command line is a thin layer over this class."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cached_property
from pathlib import Path
from types import TracebackType
from typing import Any, overload

from .adapters import Adapter, Target, open_adapter
from .apply import ApplyResult, apply_plan
from .config import Config, load_config, parse_config, resolve_url
from .core.engine import Batch, Engine, Row
from .core.generators import Registry
from .core.generators import registry as default_registry
from .core.model import DatabaseSchema
from .core.planner import Plan, build_plan
from .core.validate import DatasetValidator, Report
from .dataset import Dataset
from .errors import GenerationError
from .export import Exporter
from .safety import Assessment, assess, require_confirmation, require_writable
from .verify import verify_database

Progress = Callable[[str, int], None]


class SchemaViz:
    """Understands one database and generates data for it.

    >>> with SchemaViz.from_env("DATABASE_URL") as viz:  # doctest: +SKIP
    ...     dataset = viz.generate(tables={"users": 100, "orders": 500}, seed=12345)
    ...     dataset.export("json", "./fixtures")
    """

    def __init__(
        self,
        url: str | None = None,
        config: Config | Mapping[str, Any] | str | Path | None = None,
        *,
        schema: str | None = None,
        registry: Registry | None = None,
    ) -> None:
        if isinstance(config, Config):
            self.config = config
        elif isinstance(config, (str, Path)):
            self.config = load_config(Path(config))
        else:
            self.config = parse_config(dict(config) if config is not None else None)
        self.registry = registry or default_registry
        self.adapter: Adapter = open_adapter(
            resolve_url(self.config, url=url), schema or self.config.database.schema_name
        )
        self._plan: Plan | None = None

    @classmethod
    def from_env(
        cls,
        variable: str = "DATABASE_URL",
        config: Config | Mapping[str, Any] | str | Path | None = None,
        *,
        schema: str | None = None,
        registry: Registry | None = None,
    ) -> SchemaViz:
        """Connect with the URL in an environment variable."""
        return cls(
            resolve_url(Config(), url_env=variable), config, schema=schema, registry=registry
        )

    def with_options(
        self,
        *,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> SchemaViz:
        """A variant with other options that shares this connection.

        ``tables`` selects tables, with row counts when it is a mapping. Tables that they
        require are added.
        """
        data = self.config.model_dump(by_alias=True)
        if tables is not None:
            data["include"] = list(tables)
            if isinstance(tables, Mapping):
                for name, count in tables.items():
                    data["tables"].setdefault(name, {})["count"] = count
        for key, value in (("seed", seed), ("locale", locale)):
            if value is not None:
                data["generation"][key] = value
        _ = self.schema  # inspect once, for all variants
        variant = copy.copy(self)
        variant.config = parse_config(data, source="options")
        variant._plan = None
        return variant

    # -- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        self.adapter.close()

    def __enter__(self) -> SchemaViz:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    # -- reading -------------------------------------------------------------
    @property
    def target(self) -> Target:
        return self.adapter.target

    @cached_property
    def schema(self) -> DatabaseSchema:
        """Schema metadata. No rows are read."""
        return self.adapter.inspect()

    def inspect(self) -> DatabaseSchema:
        """Read the schema again and return it. No rows are read."""
        self.__dict__.pop("schema", None)
        self._plan = None
        return self.schema

    def plan(self) -> Plan:
        if self._plan is None:
            self._plan = build_plan(self.schema, self.config, self.registry)
        return self._plan

    def _existing(self) -> dict[str, list[Row]]:
        """Key values of tables that the user marked with ``use_existing``."""
        plan = self.plan()
        result = {}
        for name, item in plan.tables.items():
            if not item.use_existing:
                continue
            columns: dict[str, None] = {}
            for other in plan.tables.values():
                copied = [
                    str(c.params["column"])
                    for c in other.columns.values()
                    if c.generator == "from_parent" and "column" in c.params
                ]
                for fk in other.foreign_keys:
                    if fk.ref_table == name:
                        columns.update(dict.fromkeys(fk.ref_columns))
                        columns.update(dict.fromkeys(c for c in copied if item.table.has_column(c)))
            if columns:
                result[name] = self.adapter.read_keys(item.table, list(columns))
        return result

    def batches(self) -> Iterator[Batch]:
        """Generated rows, parents first. Nothing is written anywhere."""
        yield from Engine(self.plan(), existing=self._existing()).batches()

    def preview(self, rows: int = 5) -> dict[str, list[Row]]:
        """The first rows of each table, exactly as ``generate`` would produce them."""
        result: dict[str, list[Row]] = {
            n: [] for n in self.plan().order if not self.plan().tables[n].use_existing
        }
        for batch in self.batches():
            missing = rows - len(result[batch.table])
            if missing > 0:
                result[batch.table].extend(batch.rows[:missing])
        return result

    # -- writing files -------------------------------------------------------
    @overload
    def generate(
        self,
        out: None = None,
        *,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Dataset: ...

    @overload
    def generate(
        self,
        out: str | Path,
        *,
        format: str = "json",
        overwrite: bool = False,
        progress: Progress | None = None,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Report: ...

    def generate(
        self,
        out: str | Path | None = None,
        *,
        format: str = "json",
        overwrite: bool = False,
        progress: Progress | None = None,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Dataset | Report:
        """Describe a dataset, or write it right away when ``out`` is given.

        The database is not changed.
        """
        variant = self
        if tables is not None or seed is not None or locale is not None:
            variant = self.with_options(tables=tables, seed=seed, locale=locale)
        if out is None:
            variant.plan().raise_for_errors()
            return Dataset(variant)
        return variant._write(out, format=format, overwrite=overwrite, progress=progress)

    def _write(
        self, out: str | Path, *, format: str, overwrite: bool, progress: Progress | None
    ) -> Report:
        plan = self.plan()
        plan.raise_for_errors()
        existing = self._existing()
        counts = {n: t.count for n, t in plan.tables.items() if not t.use_existing}
        validator = DatasetValidator(self.schema, counts, existing)
        with Exporter(Path(out), plan, format, overwrite=overwrite) as exporter:
            for batch in Engine(plan, existing=existing).batches():
                validator.consume(batch)
                exporter.write(batch)
                if progress:
                    progress(batch.table, len(batch.rows))
            report = validator.finish()
            if not report.ok:
                worst = report.failures[0]
                raise GenerationError(
                    f"The dataset failed validation and was discarded: {worst.table}, {worst.rule} "
                    f"({worst.violations} violations, for example {worst.example}).",
                    suggestion="A custom rule may break a constraint. If not, please report a bug.",
                )
            exporter.finish(report)
        return report

    # -- writing to the database ---------------------------------------------
    def assess(self) -> Assessment:
        return assess(self.target, allowed_hosts=self.config.safety.allowed_hosts)

    def check_writable(self, confirm: str | None) -> None:
        """Raise unless the target may be written to and was named correctly."""
        require_writable(self.assess(), self.target)
        require_confirmation(self.target, confirm)

    def apply(self, *, confirm: str | None, progress: Progress | None = None) -> ApplyResult:
        """Insert the dataset in one transaction.

        ``confirm`` must be the name of the target database. Production targets are
        always refused.
        """
        self.check_writable(confirm)
        plan = self.plan()
        plan.raise_for_errors()
        offsets = {
            (name, c.column.name): self.adapter.highest_key(item.table, c.column.name)
            for name, item in plan.tables.items()
            for c in item.columns.values()
            if c.generator == "sequence" and c.source == "type"
        }
        engine = Engine(plan, existing=self._existing(), offsets=offsets)
        return apply_plan(self.adapter, plan, engine, progress)

    def verify(self, expected: Mapping[str, int] | None = None) -> Report:
        """Check every constraint in the database with read-only queries."""
        return verify_database(self.adapter, self.schema, expected=expected)
