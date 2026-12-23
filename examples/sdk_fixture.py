"""Create a small JSON fixture from a database schema.

DATABASE_URL=sqlite:///shop_dev.db python examples/sdk_fixture.py
"""

from __future__ import annotations

from schemaviz import SchemaViz

with SchemaViz.from_env("DATABASE_URL") as app:
    schema = app.inspect()
    print(f"{len(schema.tables)} tables found")

    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    for user in dataset.preview(3)["users"]:
        print(user["first_name"], user["email"])

    dataset.export("json", "./fixtures", overwrite=True)
    print(f"{len(dataset)} rows written to ./fixtures")
