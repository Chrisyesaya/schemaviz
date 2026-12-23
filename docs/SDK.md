# Python SDK

```python
from schemaviz import SchemaViz

with SchemaViz.from_env("DATABASE_URL") as app:
    schema = app.inspect()
    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    print(dataset.preview(3)["users"])
    dataset.export("json", "./fixtures")
```

The package is typed. Close the object, or use `with`.

## `SchemaViz`

| Call | Result |
| --- | --- |
| `SchemaViz(url=None, config=None, *, schema=None, registry=None)` | `config` is a dictionary, a path to a YAML file, or a `Config` |
| `SchemaViz.from_env(variable="DATABASE_URL", config=None, ...)` | the same, with the URL from a variable |
| `inspect()` | reads the schema again and returns a `DatabaseSchema` |
| `schema` | the schema, read once |
| `plan()` | the `Plan`: `order`, `tables`, `issues`, `errors`, `total_rows` |
| `preview(rows=5)` | the first rows of each table |
| `generate(tables=..., seed=..., locale=...)` | a `Dataset` |
| `generate(out, format="json", ...)` | writes files at once and returns a `Report` |
| `apply(confirm=...)` | inserts everything in the configuration |
| `verify(expected=None)` | a `Report` about the database; `expected` maps tables to minimum row counts |

`tables` is a list of names, or a mapping of names to row counts. Tables that the selection requires
are added; `dataset.row_counts` shows them all.

## `Dataset`

A dataset is a description, not a list in memory. Each call generates the same rows again.

| Call | Result |
| --- | --- |
| `preview(rows=5)` | the first rows of each table |
| `rows(table)` | an iterator over one table |
| `batches()` | an iterator over everything, parents first |
| `to_dict()` | all rows in memory, for small fixtures |
| `export(format, directory, overwrite=False)` | validated `json`, `csv` or `sql` files |
| `apply(confirm="database_name")` | one transaction; production is refused |
| `row_counts`, `len(dataset)`, `plan` | what it contains |

## Errors

All expected errors derive from `SchemaVizError` and have `message` and `suggestion`:
`ConfigError`, `ConnectionFailedError`, `PlanError`, `GenerationError`, `SafetyError`, `ApplyError`.

```python
from schemaviz import SchemaVizError

try:
    dataset.apply(confirm="shop_dev")
except SchemaVizError as error:
    print(error.message, error.suggestion)
```

## Custom generators

```python
from schemaviz import SchemaViz, registry

mine = registry.copy()


@mine.register("vat_id")
def vat_id(ctx, *, country="DE"):
    """A made-up VAT number."""
    return lambda row: f"{country}{ctx.rng.randrange(10**9):09d}"


rules = {"tables": {"suppliers": {"columns": {"vat": {"generator": "vat_id"}}}}}
app = SchemaViz("sqlite:///dev.db", rules, registry=mine)
```

Use only `ctx.rng` for randomness. Return a `Values` object with `size` and `at` when the values can be
counted, and unique columns will use every one of them.

A complete script is in [examples/sdk_fixture.py](../examples/sdk_fixture.py), and a pytest fixture in
the [CI guide](ci.md#locally-with-pytest).
