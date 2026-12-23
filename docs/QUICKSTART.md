# Quickstart

Five minutes from an empty database to verified test data. You need Python 3.10 or newer.

## 1. Install

SchemaViz is not on PyPI yet, so install it from a checkout:

```bash
git clone https://github.com/Chrisyesaya/schemaviz
cd schemaviz
pip install .
```

For a server database, add its driver, for example `pip install ".[postgres]"`. See
[installation](installation.md).

## 2. Get a database

Use your own development database, or create the example shop:

```bash
python -c "import sqlite3; sqlite3.connect('shop_dev.db').executescript(open('examples/shop.sql').read())"
```

```bash
export DATABASE_URL=sqlite:///shop_dev.db              # macOS, Linux
$env:DATABASE_URL = "sqlite:///shop_dev.db"            # Windows PowerShell
```

## 3. Choose an interface

**Browser**

```bash
schemaviz ui
```

Add the connection, open *Generate*, and insert. The [interface guide](GUI.md) shows each page.

**Terminal**

```bash
schemaviz inspect
schemaviz preview
schemaviz apply --confirm shop_dev.db
schemaviz verify
```

**Python**

```python
from schemaviz import SchemaViz

with SchemaViz.from_env("DATABASE_URL") as app:
    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    dataset.export("json", "./fixtures")
```

## Next

- Change how a column is filled: [configuration](configuration.md)
- Use it in a pipeline: [CI/CD](ci.md)
- Understand what protects your data: [safety](safety.md)
