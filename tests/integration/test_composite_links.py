"""A cycle in which the updated table has a composite key."""

from __future__ import annotations

from schemaviz import SchemaViz


def test_cycle_with_a_composite_key(make_db) -> None:
    url = make_db(
        """CREATE TABLE a (region TEXT NOT NULL, code INT NOT NULL, b_id INT REFERENCES b(id),
             PRIMARY KEY (region, code));
           CREATE TABLE b (id INTEGER PRIMARY KEY, a_region TEXT NOT NULL, a_code INT NOT NULL,
             FOREIGN KEY (a_region, a_code) REFERENCES a(region, code));"""
    )
    with SchemaViz(url, {"generation": {"null_probability": 0}}) as viz:
        result = viz.apply(confirm="dev.db")
        assert result.linked == 100
        assert viz.verify().ok
