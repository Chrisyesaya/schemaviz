# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change the data that a
seed produces; such changes are always listed here.

## [Unreleased]

## [1.0.0] - Not released yet

The same settings and seed still produce the same data as in 0.3.0, except in text columns with the names
below.

### Added

- Columns named `middle_name`, `timezone`, `time_zone` or `tz` get fitting values. Thanks to
  @AndresBarriosProgramacion26.
- In the interface, the generators are sorted into groups such as People and Dates and times, and say what they
  produce.

### Fixed

- The interface for screen readers and the keyboard: the theme button has a name on narrow screens, each page has a
  heading, and lists that scroll can be reached with the Tab key.
- A filter that matches no table, and an empty list of runs, say what to do next.

## [0.3.0] - 2026-12-23

The same settings and seed still produce the same data as in 0.2.0, except in PostgreSQL columns with a
domain, an array or an interval, as described below.

### Added

- Schema files: `inspect`, `init`, `plan`, `preview` and `generate` can read an SQL script with
  `--schema-file` instead of a database. Also in the interface, in `schemaviz.yaml` and in Python with
  `SchemaViz.from_file`.
- PostgreSQL arrays and intervals get values, with the new generators `array` and `duration`. Before, such
  columns stayed NULL, or stopped the plan when they were mandatory. CHECK constraints on intervals are
  understood. JSON and CSV files hold durations as ISO 8601, such as `PT1H30M`.
- `schemaviz distribution` shows how the generated values of each column are spread: NULL, extremes, mean,
  median, percentiles, histograms and frequent values, also for arrays and intervals. The interface has it as
  charts, Python as `distribution()`. `generate --distribution` adds it to the manifest under a new key.

### Changed

- The interface shows *Export files* as the main action when there is no database to insert into.

### Fixed

- PostgreSQL: the size and all constraints of a domain are respected. Before, text could be too long and
  values could break the rule of the domain, so the same seed gives other data for such columns.
- Interface: the insert and export dialogs wait for the latest change, so the number of rows they show is
  the number that is written.
- SQLite: references that write the name of a table or column in another case are found. Before,
  inspection could stop with "Table not found".

## [0.2.0] - 2026-12-23

The same settings and seed still produce the same data as in 0.1.0.

### Added

- `schemaviz generators --json` lists parameters and required fields for scripts.
- Interface: the border between the column rules and the preview can be moved.
- Python 3.14 is listed as supported.

### Changed

- Interface: larger text in the diagram, and table names that stay readable from far away.
- Interface: the *Generate* page shows more columns and rows. The preview follows the open table, and
  locale, dates and batch size moved into one menu.
- Interface: on a phone, every page is in a bar at the bottom, and the diagram starts at a readable
  size.

### Fixed

- Interface: double-clicking a table in the diagram opens its details.
- Interface: long paths stay inside the connection form on small screens.
- Interface: closing the page during a request no longer prints a traceback in the terminal.

## [0.1.0] - 2026-12-23

First version.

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
- Command line interface, typed Python SDK, and a local graphical interface with a relationship
  diagram that can be saved as an image, a schema explorer and a generation workspace.
