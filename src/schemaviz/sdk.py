"""The Python API. The command line is a thin layer over this class."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from functools import cached_property
from pathlib import Path
from types import TracebackType
from typing import Any

from .adapters import Adapter, Target, open_adapter
from .apply import ApplyResult, apply_plan
from .config import Config, load_config, parse_config, resolve_url
from .core.engine import Batch, Engine, Row
from .core.generators import Registry
from .core.generators import registry as default_registry
from .core.model import DatabaseSchema
from .core.planner import Plan, build_plan
from .core.validate import DatasetValidator, Report
from .errors import GenerationError
from .export import Exporter
from .safety import Assessment, assess, require_confirmation, require_writable
from .verify import verify_database

Progress = Callable[[str, int], None]


class SchemaViz:
    """Understands one database and generates data for it.

    >>> with SchemaViz("sqlite:///dev.db", {"generation": {"seed": 7}}) as viz:  # doctest: +SKIP
    ...     viz.generate("out", format="json")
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
    def generate(
        self,
        out: str | Path,
        *,
        format: str = "json",
        overwrite: bool = False,
        progress: Progress | None = None,
    ) -> Report:
        """Write a validated dataset. The database is not changed."""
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

    def apply(self, *, confirm: str | None, progress: Progress | None = None) -> ApplyResult:
        """Insert the dataset in one transaction.

        ``confirm`` must be the name of the target database. Production targets are
        always refused.
        """
        require_writable(self.assess(), self.target)
        require_confirmation(self.target, confirm)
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
