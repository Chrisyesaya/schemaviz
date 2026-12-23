from __future__ import annotations

import json

import pytest

from schemaviz import Dataset, SchemaViz
from schemaviz.errors import ConfigError, PlanError


def test_documented_example(shop, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", shop)
    app = SchemaViz.from_env("DATABASE_URL")
    schema = app.inspect()
    assert "users" in schema.tables

    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    assert isinstance(dataset, Dataset)
    assert dataset.row_counts["orders"] == 500
    assert "products" not in dataset.row_counts
    assert "seed 12345" in repr(dataset)
    assert len(dataset.preview(3)["users"]) == 3

    assert dataset.export("json", tmp_path / "fixtures").ok
    stored = json.loads((tmp_path / "fixtures" / "users.json").read_text(encoding="utf-8"))
    assert [r["email"] for r in stored] == [r["email"] for r in dataset.rows("users")]
    assert dataset.to_dict()["users"] == list(dataset.rows("users"))

    dataset.apply(confirm="dev.db")
    assert app.verify({"orders": 500}).ok
    app.close()


def test_variants_do_not_change_each_other(shop) -> None:
    with SchemaViz(shop) as viz:
        one = viz.generate(tables=["products"], seed=1)
        two = viz.generate(tables={"products": 5}, seed=2)
        assert (len(one), len(two)) == (100, 5)
        assert viz.config.generation.seed == 0
        assert list(one.rows("products"))[:5] != list(two.rows("products"))


def test_mistakes_surface_early(shop) -> None:
    with SchemaViz(shop) as viz:
        with pytest.raises(ConfigError, match="Unknown table"):
            viz.generate(tables={"user": 1})
        with pytest.raises(PlanError):
            viz.generate(tables={"orders": 2, "payments": 9})
        with pytest.raises(ConfigError, match="not part of"):
            next(viz.generate(tables=["products"]).rows("users"))
