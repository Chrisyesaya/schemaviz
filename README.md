# SchemaViz

**Understand your schema. Generate better test data.**

Point SchemaViz at an existing database. It reads the schema, works out the order of the
tables, and produces realistic rows that satisfy the foreign keys, unique keys and CHECK
constraints it finds there. You do not write seed scripts, and you do not repair failed inserts.

Use it from the terminal, from Python, or in a local browser interface. All three share one engine.
SchemaViz is a test data generator; its diagram exists to help you understand a plan.

![The generation workspace with column rules and a live preview](docs/images/gui-generate.png)

> **Status: release candidate for 0.1.0, not published to PyPI yet.** See
> [supported databases](#supported-databases) and [known limitations](docs/limitations.md).

## Why use it

- **It understands relationships.** Composite keys, hierarchies, circular references, junction
  tables, and several references that must share the same tenant.
- **It shows its plan first.** You see the order, the row counts, and every constraint it could
  not interpret, before anything is generated.
- **It is hard to misuse.** Inspection is read-only. Writes go in one transaction, need the name
  of the database as confirmation, and are refused when the target looks like production.
- **It is reproducible.** The same schema, configuration, versions and seed give the same files,
  byte for byte.
- **It is obviously synthetic.** Emails use reserved domains such as `example.com`, never a real
  provider.
- **It works offline.** No account, no cloud, no AI service, no telemetry.

## Quickstart

Python 3.10 or newer is required. Until the first release, install from a checkout:

```bash
git clone https://github.com/Chrisyesaya/schemaviz
cd schemaviz
pip install .                 # SQLite
pip install ".[postgres]"     # or: mysql, mssql
```

Use your own development database, or create a small one to try:

```bash
python -c "import sqlite3; sqlite3.connect('shop_dev.db').executescript(open('examples/shop.sql').read())"
export DATABASE_URL=sqlite:///shop_dev.db        # PowerShell: $env:DATABASE_URL = "sqlite:///shop_dev.db"
```

**In the browser**

```bash
schemaviz ui
```

**In the terminal**

```bash
schemaviz inspect                          # tables, keys and relationships
schemaviz plan                             # what would be generated, and in which order
schemaviz preview                          # sample rows, nothing is written
schemaviz generate --format csv            # files in ./schemaviz-data
schemaviz apply --confirm shop_dev.db      # insert, in one transaction
schemaviz verify                           # check every constraint in the database
```

**In Python**

```python
from schemaviz import SchemaViz

with SchemaViz.from_env("DATABASE_URL") as app:
    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    print(dataset.preview(3)["users"])
    dataset.export("json", "./fixtures")
```

Applications in any language can use the JSON, CSV and SQL files, or the rows in the database.

![A generation plan in the terminal](docs/images/plan.svg)

## Adjust what you need

`schemaviz init` writes a `schemaviz.yaml` with every table. Columns are inferred, so add rules
only where you want something else:

```yaml
version: 1
database:
  url_env: DATABASE_URL
generation:
  seed: 42
  locale: en_US
tables:
  users:
    count: 100
    columns:
      status: { generator: choice, values: [active, inactive], weights: [9, 1] }
  orders:
    count: 500
    columns:
      total_amount: { generator: decimal, min: 10, max: 5000 }
  payments:
    count: 500
    columns:
      amount: { generator: from_parent, column: total_amount }   # equals the order's total
```

All options are in the [configuration guide](docs/configuration.md).

## Supported databases

| Database | Status | Extra |
| --- | --- | --- |
| SQLite 3.35+ | Tested on Linux, macOS and Windows | none |
| PostgreSQL 14 and 17 | Tested against real servers | `postgres` |
| MySQL 8.4 | Tested against a real server | `mysql` |
| MariaDB 11.4 | Tested against a real server | `mysql` |
| SQL Server 2022 | Tested against a real server | `mssql` |

The same [integration tests](tests/integration) run on each of them in CI, including types that exist
in one engine only. Other versions may work but are not tested. Details and connection examples are
in the [database guide](docs/DATABASE_SUPPORT.md).

## Documentation

| Start | Use | Understand |
| --- | --- | --- |
| [Quickstart](docs/QUICKSTART.md) | [Command line](docs/CLI.md) | [Safety](docs/safety.md) |
| [Installation](docs/installation.md) | [Python SDK](docs/SDK.md) | [Reproducibility](docs/reproducibility.md) |
| [Databases](docs/DATABASE_SUPPORT.md) | [Graphical interface](docs/GUI.md) | [Limitations](docs/limitations.md) |
| [Configuration](docs/configuration.md) | [CI/CD](docs/ci.md) and [Docker](docs/docker.md) | [Architecture](docs/ARCHITECTURE.md), [performance](docs/performance.md) |

Other tools solve parts of this problem. Our [comparison](docs/COMPETITIVE_ANALYSIS.md) says what they
do better.

## Contributing

Bug reports with a small `CREATE TABLE` example are the most useful contribution. See
[CONTRIBUTING.md](CONTRIBUTING.md) and the [roadmap](docs/ROADMAP.md).

Licensed under [Apache-2.0](LICENSE).
