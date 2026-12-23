# Installation

SchemaViz needs Python 3.10 or newer. Your application does not need to use Python.

SchemaViz is not on PyPI yet. Install it from a checkout:

```bash
pip install .
```

Drivers are optional, so that you install only what you use:

| Database | Command | Driver |
| --- | --- | --- |
| SQLite | `pip install .` | part of Python |
| PostgreSQL | `pip install ".[postgres]"` | psycopg 3 |
| MySQL, MariaDB | `pip install ".[mysql]"` | PyMySQL |
| SQL Server | `pip install ".[mssql]"` | pymssql |

Check the result with `schemaviz --version`, then follow the [quickstart](../README.md#quickstart).
