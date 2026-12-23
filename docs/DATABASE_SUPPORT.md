# Database support

| Database | Tested versions | Where |
| --- | --- | --- |
| SQLite | the version bundled with Python 3.10 to 3.14 | Linux, macOS, Windows |
| PostgreSQL | 14, 17 | CI |
| MySQL | 8.4 | CI |
| MariaDB | 11.4 | CI |
| SQL Server | 2022 | CI |

The tests insert into real servers, load the exported SQL, and verify every constraint afterwards.

## Connecting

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

## Types

| Kind | SQLite | PostgreSQL | MySQL, MariaDB | SQL Server |
| --- | --- | --- | --- | --- |
| Numbers, text, dates, times | yes | yes, with `money` | yes, with `year` | yes, with `money` |
| Boolean | yes | yes | `tinyint(1)` | `bit` |
| Time zones | no such type | `timestamptz`, stored as UTC | `timestamp`, session time zone | `datetimeoffset` |
| UUID | as text | yes | as text; MariaDB `uuid` untested | `uniqueidentifier` |
| JSON | yes | `json`, `jsonb` | yes | as text |
| Enumerations | CHECK list | `enum`, domains | `enum`; `set` gets one member | CHECK list |
| Binary | yes | `bytea` | yes | `varbinary` |
| Computed columns, `rowversion` | left to the database | left to the database | left to the database | left to the database |
| Arrays, intervals, network, geometry, XML | | NULL or default, or needs a rule | NULL or default, or needs a rule | NULL or default, or needs a rule |

Constraints are read from the system catalog where the usual reflection misses them: inline UNIQUE and
CHECK in SQLite, CHECK next to a column in MariaDB, and all CHECK constraints in SQL Server.

## Permissions

Inspection needs read access to the catalog. `apply` needs INSERT and SELECT on the tables, and
UPDATE on tables with a self-reference or a circular reference. It never needs rights to create,
alter, truncate or delete anything.
