# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change the data that a
seed produces; such changes are always listed here.

## [Unreleased]

## [0.1.0]

First version. Not published yet.

### Added

- Read-only schema inspection for SQLite, PostgreSQL, MySQL, MariaDB and SQL Server, including
  native enums, JSON, time zones, domains, money and computed columns.
- Generation plans with dependency order, warnings and suggested fixes.
- Composite, shared, self-referencing and circular foreign keys, with uniform, even or skewed
  distribution over parents.
- Unique combinations without open-ended retries.
- A safe interpreter for common CHECK constraints.
- More than 50 value generators, custom generators, and rules in YAML.
- Export to JSON, CSV and SQL with a manifest and a validation report.
- Transactional bulk inserts with a production guard and confirmation by database name.
- Verification of every constraint in a live database.
- Command line interface, typed Python SDK, and a local graphical interface with a schema explorer,
  relationship diagram and generation workspace.
