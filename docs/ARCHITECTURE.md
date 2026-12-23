# Architecture

```mermaid
flowchart LR
    CLI[cli.py] --> SDK[sdk.py]
    GUI[gui/] --> SDK
    SDK --> Adapters[adapters/]
    Adapters -->|DatabaseSchema| Planner[core/planner.py]
    Config[config.py] --> Planner
    Planner -->|Plan| Engine[core/engine.py]
    Engine -->|batches| Validator[core/validate.py]
    Engine -->|batches| Export[export.py]
    Engine -->|batches| Apply[apply.py]
    Safety[safety.py] --> Apply
```

`core/` knows nothing about drivers or SQLAlchemy. It turns a `DatabaseSchema` and a `Config` into
rows, and can be tested with schemas written by hand.

| Module | Responsibility |
| --- | --- |
| `core/model.py` | Immutable description of tables, columns and constraints |
| `core/graph.py` | Order of tables, cycles, required parents, Mermaid output |
| `core/checks.py` | Parser and three-valued evaluator for CHECK expressions; bounds and lists derived from them |
| `core/infer.py` | Column name and type → generator |
| `core/generators.py`, `core/pools.py` | Registry, built-in generators, people and places |
| `core/planner.py` | The plan: roles of columns, counts, problems and suggestions |
| `core/engine.py` | Rows from a plan |
| `core/validate.py` | Second opinion on the rows, computed from the schema alone |
| `adapters/` | Inspection, read-only connections and engine differences |
| `linking.py` | How database-assigned keys travel through references |
| `apply.py`, `export.py`, `verify.py` | Insert, write files, check a live database |
| `sdk.py`, `dataset.py` | Public Python API |
| `gui/server.py` | Local HTTP server: token, Host and Origin checks, static files |
| `gui/service.py`, `gui/store.py` | What the interface can do; saved connections and recent runs |
| `gui/static/` | The interface: plain JavaScript modules, no build step, no external files |
| `safety.py` | Whether a target may be written to |

## How the difficult parts work

**Unique combinations.** When every part of a unique key can be enumerated (references, choices,
ranges, patterns), the engine numbers all combinations and visits them in a seeded permutation that
uses constant memory. A junction table can therefore be filled to its last pair. Other unique keys
get a bounded number of attempts, with a row-specific suffix for text.

**Shared columns.** With `(tenant_id, user_id)` and `(tenant_id, project_id)`, the wider reference
chooses first, and the next one picks only among parents that match the columns already set.

**Cycles.** Strongly connected tables are cut at a nullable reference. Those rows are inserted with
NULL and updated in the same transaction. If the cut must be mandatory, the constraint has to be
deferrable.

**Keys assigned by the database.** The engine counts 1, 2, 3 in its own numbering. `apply` lets the
database assign the real keys, reads them back, and translates every column whose value comes from
such a key, also through several levels. Sequences therefore stay correct, and existing rows are
never in the way. SQL exports contain explicit keys and move PostgreSQL sequences at the end.

**Reading keys back.** PostgreSQL, SQLite and SQL Server return generated keys with the insert. MySQL
has no such feature, so the adapter reads all keys above the previous maximum inside a REPEATABLE READ
snapshot, which cannot contain rows of other sessions. Links are then written with one UPDATE for 100
rows.

**Validation.** The validator recomputes all rules without using engine state. It shares the inspected
schema, though, so it cannot see a constraint that inspection missed. The database is the last check,
which is why the integration tests insert into real servers.
