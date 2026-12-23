# Configuration

`schemaviz init` creates `schemaviz.yaml`, which every command reads from the current directory.
Use `--config FILE` for another one. Mistakes are reported with their location.

```yaml
version: 1

database:
  url_env: DATABASE_URL        # variable that holds the URL
  # url: sqlite:///./dev.db    # allowed only without a password
  # schema: public

generation:
  seed: 42
  locale: en_US                # any Faker locale
  default_count: 100           # rows for tables without a count
  batch_size: 1000
  null_probability: 0.1        # for nullable columns
  start: 2024-01-01            # window for dates; fixed, so that a seed is reproducible
  end: 2026-01-01

include: all                   # or "listed" (the tables below), or a list of names
exclude: [audit_log]

tables:
  users:
    count: 200
    columns:
      nickname: { null_probability: 0.5 }
      plan: { generator: choice, values: [free, pro], weights: [4, 1] }
  countries:
    use_existing: true         # reference the rows that are already there

profiles:
  small: { scale: 0.1 }
  load: { scale: 100, seed: 7, counts: { countries: 50 } }

safety:
  allowed_hosts: [db.test.internal]
```

Options on the command line win over the file: `--seed`, `--rows`, `--schema`, `--profile`, and
`--table users=50` (repeatable; it also selects only those tables and their required parents).

## How a column is filled

The first rule that applies wins. `schemaviz plan --columns` shows the choice for every column.

1. Your rule in `columns`.
2. A foreign key: a value of a generated (or existing) parent row.
3. A key assigned by the database: left to the database.
4. A CHECK equation, such as `total = quantity * price`.
5. A CHECK list or an enum: one of the allowed values.
6. The name of the column, such as `email` or `created_at`.
7. The database default, if there is one.
8. The type.

`use_existing: true` is the only option that reads rows of your tables during generation: it reads
their key columns, and columns that you copy with `from_parent`.

## Generators

`schemaviz generators` lists all of them with their parameters. The most useful in rules:

| Generator | Parameters | Example |
| --- | --- | --- |
| `choice` | `values`, `weights` | `{ generator: choice, values: [a, b] }` |
| `integer`, `decimal`, `money` | `min`, `max` | `{ generator: money, min: 5, max: 900 }` |
| `pattern` | `pattern` | `{ generator: pattern, pattern: "INV-####-??" }` |
| `timestamp`, `date` | `start`, `end` | `{ generator: date, start: 2025-01-01, end: 2025-06-30 }` |
| `from_parent` | `column`, `via` | `{ generator: from_parent, column: total_amount }` |
| `constant` | `value` | `{ generator: constant, value: EUR }` |
| `faker` | `method` and its arguments | `{ generator: faker, method: license_plate }` |
| `reference` | `distribution` | `{ generator: reference, distribution: skewed }` on a foreign key |
| `default` | | leave the column to the database default |

`reference` controls how often parents are used: `uniform` (at random, the default), `even` (equal
shares) or `skewed` (a few parents get most of the rows, like real customers). It has no effect on
references inside a unique key made only of references.

Columns of one row agree with each other: first name, last name, username and email belong to one
person, and city, state, postal code and country to one place. A row is never created before the
rows it references.

## Your own generators

Put the function in a module and name it with `--plugin`. The module is executed.

```python
# my_generators.py
from schemaviz import generator


@generator("vat_id")
def vat_id(ctx, *, country="DE"):
    """A made-up VAT number."""
    return lambda row: f"{country}{ctx.rng.randrange(10**9):09d}"
```

```bash
schemaviz preview --plugin my_generators
```

Use only `ctx.rng` for randomness, so that the output stays reproducible.
