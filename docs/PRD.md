# Product requirements: MVP

## Problem

Test data for a database with real constraints is tedious: insert order, unique pairs, checks and
circular references break hand-written scripts whenever the schema changes.

## Workflow

connect → inspect → init → plan → preview → generate or apply → verify. Every step is optional except
the last one you need.

## Requirements and evidence

| Requirement | Evidence |
| --- | --- |
| Inspect an existing database, read-only | `test_full_workflow`, `test_inspection_connection_cannot_write` |
| Understand composite, shared, self and circular references | `test_databases.py`, `test_core.py` |
| Valid unique keys, up to capacity | `test_unique_pairs_up_to_the_last_combination` |
| CHECK constraints are honored or reported, never executed as code | `test_checks.py` |
| Realistic, coherent rows | `test_rows_are_coherent`, `docs/images/preview.svg` |
| Configuration with helpful errors | `test_config_and_safety.py` |
| Preview without writing | `test_full_workflow` |
| JSON, CSV and SQL files | `test_sql_export_loads_and_leaves_sequences_usable`, `test_output_is_byte_identical_for_a_seed` |
| Insert only with consent, never into production | `test_apply_needs_the_database_name`, `test_production_names_are_refused` |
| Complete rollback on failure | `test_failure_rolls_back_every_table` |
| Verify a database | `test_verify_finds_real_violations` |
| Reproducible by seed | `test_same_seed_same_data_whatever_the_batch_size` |
| Credentials stay private | `test_connection_errors_hide_the_password`, `test_password_in_the_file_is_refused_without_echoing_it` |
| Graphical interface with the same engine and safety rules | `tests/gui` |
| Python SDK with reusable datasets | `test_documented_example` |
| 100,000 rows in seconds | [performance](performance.md) |

## Out of scope for the MVP

Schema files as input, several schemas in one run, arrays and geometry, distribution checks,
anonymization, Oracle and CockroachDB.
