"""Measure generation, export and insert speed.

    python benchmarks/run.py 1000 10000 100000          # SQLite, in a temporary file
    BENCHMARK_URL=... python benchmarks/run.py 10000    # a disposable server database

The sizes are approximate row totals over five tables with generated keys, a hierarchy, a
junction table and unique columns. The tables are created with the prefix ``bench_`` and
must not exist yet.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import sqlalchemy as sa

from schemaviz import SchemaViz


def schema(metadata: sa.MetaData, prefix: str) -> None:
    def table(name: str, *items: sa.schema.SchemaItem) -> None:
        sa.Table(prefix + name, metadata, *items)

    def key(name: str, target: str, **options: bool) -> sa.Column[int]:
        return sa.Column(
            name, sa.Integer, sa.ForeignKey(f"{prefix}{target}.id"), autoincrement=False, **options
        )

    identity = lambda: sa.Column("id", sa.Integer, primary_key=True)  # noqa: E731
    created = lambda: sa.Column("created_at", sa.DateTime, nullable=False)  # noqa: E731
    table(
        "users",
        identity(),
        sa.Column("first_name", sa.String(50), nullable=False),
        sa.Column("email", sa.String(120), nullable=False, unique=True),
        key("referrer_id", "users"),
        created(),
    )
    table(
        "products",
        identity(),
        sa.Column("sku", sa.String(12), nullable=False, unique=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("price", sa.Numeric(10, 2), nullable=False),
    )
    table(
        "orders",
        identity(),
        key("user_id", "users", nullable=False),
        sa.Column("total", sa.Numeric(10, 2), nullable=False),
        created(),
    )
    table(
        "items",
        key("order_id", "orders", primary_key=True),
        key("product_id", "products", primary_key=True),
        sa.Column("quantity", sa.Integer, nullable=False),
    )
    table(
        "payments",
        identity(),
        key("order_id", "orders", nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        created(),
    )


def timed(action: Callable[[], object]) -> float:
    start = time.perf_counter()
    action()
    return time.perf_counter() - start


def measure(url: str, rows: int, directory: Path) -> str:
    prefix = f"bench_{rows}_"
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    metadata = sa.MetaData()
    schema(metadata, prefix)
    metadata.create_all(engine)
    shares = {"users": 0.15, "products": 0.05, "orders": 0.25, "items": 0.4, "payments": 0.15}
    config = {
        "generation": {"seed": 1},
        "include": "listed",
        "tables": {prefix + n: {"count": max(5, int(rows * s))} for n, s in shares.items()},
    }
    try:
        with SchemaViz(url, config) as viz:
            total = viz.plan().total_rows
            times = [
                timed(lambda: sum(len(b.rows) for b in viz.batches())),
                timed(lambda: viz.generate(directory / str(rows), format="csv")),
                timed(lambda: viz.apply(confirm=viz.target.database)),
            ]
            tracemalloc.start()
            sum(len(b.rows) for b in viz.batches())
            peak = tracemalloc.get_traced_memory()[1] / 1e6
            tracemalloc.stop()
    finally:
        metadata.drop_all(engine)  # only the tables created above
        engine.dispose()
    speeds = " | ".join(f"{t:.1f} s ({total / t:,.0f}/s)" for t in times)
    return f"| {total:,} | {speeds} | {peak:.0f} MB |"


if __name__ == "__main__":
    print("| Rows | Generate | Generate, validate, write CSV | Generate, insert | Peak memory |")
    print("| ---: | ---: | ---: | ---: | ---: |")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        file = Path(folder) / "bench.db"
        file.touch()
        address = os.environ.get("BENCHMARK_URL") or f"sqlite:///{file.as_posix()}"
        for size in [int(a) for a in sys.argv[1:]] or [1000, 10_000]:
            print(measure(address, size, Path(folder)), flush=True)
