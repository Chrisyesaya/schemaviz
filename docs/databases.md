# Connecting to a database

SchemaViz takes a [SQLAlchemy URL](https://docs.sqlalchemy.org/en/20/core/engines.html#database-urls).
Keep it in an environment variable, so that the password stays out of your shell history:

```bash
export DATABASE_URL='postgresql://app:secret@localhost:5432/shop_dev'
schemaviz connect
schemaviz connect --url-env ANOTHER_VARIABLE
```

`DATABASE_URL` is the default name. Percent-encode special characters in a password: `p@ss/1`
becomes `p%40ss%2F1`.

| Database | URL |
| --- | --- |
| SQLite | `sqlite:///./dev.db` (relative) or `sqlite:////var/data/dev.db` (absolute) |
| PostgreSQL | `postgresql://user:password@localhost:5432/mydb` |
| MySQL | `mysql://user:password@localhost:3306/mydb` |
| MariaDB | `mariadb://user:password@localhost:3306/mydb` |
| SQL Server | `mssql://user:password@localhost:1433/mydb` |

You can name another installed driver, such as `mssql+pyodbc://...?driver=ODBC+Driver+18+for+SQL+Server`.
Only the drivers in the [installation guide](installation.md) are tested.

Use `--schema NAME`, or `database.schema` in the configuration, for a schema other than the default.

## What differs between engines

| | SQLite | PostgreSQL | MySQL, MariaDB | SQL Server |
| --- | --- | --- | --- | --- |
| Inspection is read-only | file opened read-only | read-only transaction | read-only session | only SELECT statements; not enforced |
| Whole run rolls back on failure | yes | yes | InnoDB only; other tables are refused | yes |
| Mandatory circular references | yes, checked at commit | if DEFERRABLE | no | no |
| Rows whose key is needed later | bulk | bulk | one statement per row, slower | bulk |

## Permissions

Inspection needs read access to the catalog. `apply` needs INSERT and SELECT on the tables, and
UPDATE on tables with a self-reference or a circular reference. It never needs rights to create,
alter, truncate or delete anything.
