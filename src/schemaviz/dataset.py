"""A dataset that is generated when it is used, and never held in memory as a whole."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .apply import ApplyResult
from .core.engine import Batch, Row
from .core.planner import Plan
from .core.validate import Report
from .errors import ConfigError

if TYPE_CHECKING:
    from .sdk import SchemaViz


class Dataset:
    """Rows defined by a schema, a configuration and a seed.

    Every method produces the same rows, because generation is deterministic. Keep the
    :class:`SchemaViz` object open while you use it.
    """

    def __init__(self, source: SchemaViz) -> None:
        self._source = source

    @property
    def plan(self) -> Plan:
        return self._source.plan()

    @property
    def row_counts(self) -> dict[str, int]:
        return {n: t.count for n, t in self.plan.tables.items() if not t.use_existing}

    def __len__(self) -> int:
        return self.plan.total_rows

    def __repr__(self) -> str:
        seed = self.plan.config.generation.seed
        return f"<Dataset {len(self)} rows in {len(self.row_counts)} tables, seed {seed}>"

    def batches(self) -> Iterator[Batch]:
        """All rows, parents first."""
        return self._source.batches()

    def rows(self, table: str) -> Iterator[Row]:
        """The rows of one table."""
        if table not in self.row_counts:
            raise ConfigError(
                f"'{table}' is not part of this dataset.",
                suggestion=f"It has: {', '.join(self.row_counts)}.",
            )
        for batch in self.batches():
            if batch.table == table:
                yield from batch.rows
            elif self.plan.order.index(batch.table) > self.plan.order.index(table):
                return

    def preview(self, rows: int = 5) -> dict[str, list[Row]]:
        """The first rows of each table."""
        return self._source.preview(rows)

    def to_dict(self) -> dict[str, list[dict[str, Any]]]:
        """All rows in memory. Meant for small datasets, such as test fixtures."""
        result: dict[str, list[dict[str, Any]]] = {name: [] for name in self.row_counts}
        for batch in self.batches():
            result[batch.table].extend(batch.rows)
        return result

    def export(
        self,
        format: str,
        directory: str | Path,
        *,
        overwrite: bool = False,
        progress: Callable[[str, int], None] | None = None,
    ) -> Report:
        """Validate the dataset and write it as ``json``, ``csv`` or ``sql``."""
        return self._source._write(directory, format=format, overwrite=overwrite, progress=progress)

    def apply(
        self, *, confirm: str | None, progress: Callable[[str, int], None] | None = None
    ) -> ApplyResult:
        """Insert the dataset. ``confirm`` must be the name of the database."""
        return self._source.apply(confirm=confirm, progress=progress)
