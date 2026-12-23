# Roadmap

## Done: 0.1.0 (MVP)

Core engine, five database adapters, CLI, Python API, exports, transactional insert, verification.

## Next: 0.2

- Schema files as input (`CREATE TABLE`), for projects without a running database
- Arrays and intervals
- Benchmarks for client/server engines, and faster key retrieval on MariaDB
- Value distributions in the validation report
- Several schemas in one run

## Later

- Oracle and CockroachDB
- A local, read-only schema explorer
- Parquet export
- Optional AI-assisted rules, never required and never on by default

## Good first issues

- Add cities for another country in `core/pools.py`
- Recognize more column names in `core/infer.py`, for example `iban` or `timezone`
- Localized product names and categories
- Support `POSITION`, `ROUND` or `CONCAT` in CHECK constraints
- Print `schemaviz generators` as JSON
