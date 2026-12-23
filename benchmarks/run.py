"""Measure generation, export and insert speed on the example shop schema.

python benchmarks/run.py 1000 10000 100000
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path

from schemaviz import SchemaViz

DDL = (Path(__file__).parent.parent / "examples" / "shop.sql").read_text(encoding="utf-8")


def timed(action: Callable[[], object]) -> float:
    start = time.perf_counter()
    action()
    return time.perf_counter() - start


def measure(orders: int, directory: Path) -> str:
    path = directory / f"bench{orders}.db"
    connection = sqlite3.connect(path)
    connection.executescript(DDL)
    connection.close()
    config = {
        "generation": {"seed": 1, "default_count": max(10, orders // 10)},
        "tables": {"orders": {"count": orders}, "order_items": {"count": orders}},
    }
    with SchemaViz(f"sqlite:///{path.as_posix()}", config) as viz:
        rows = viz.plan().total_rows
        times = [
            timed(lambda: sum(len(b.rows) for b in viz.batches())),
            timed(lambda: viz.generate(directory / f"csv{orders}", format="csv")),
            timed(lambda: viz.apply(confirm=path.name)),
        ]
        tracemalloc.start()
        sum(len(b.rows) for b in viz.batches())
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
    speeds = " | ".join(f"{t:.1f} s ({rows / t:,.0f}/s)" for t in times)
    return f"| {rows:,} | {speeds} | {peak:.0f} MB |"


if __name__ == "__main__":
    print("| Rows | Generate | Generate, validate, write CSV | Generate, insert | Peak memory |")
    print("| ---: | ---: | ---: | ---: | ---: |")
    with tempfile.TemporaryDirectory() as folder:
        for size in [int(a) for a in sys.argv[1:]] or [1000, 10_000]:
            print(measure(size, Path(folder)), flush=True)
