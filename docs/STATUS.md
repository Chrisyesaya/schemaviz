# Status

Updated 2026-12-23. Read this first when you resume work.

## State

The MVP (roadmap 0.1.0) is complete on `main`. The repository is private and nothing is published.

CI passes on Linux with Python 3.10 to 3.14, on Windows and macOS with 3.12, and against real
PostgreSQL 14 and 17, MySQL 8.4, MariaDB 11.4 and SQL Server 2022 servers. Evidence for each
requirement is in the [PRD](PRD.md#requirements-and-evidence).

## Not verified

- The release workflow has never run, because no version tag exists yet. Its script for release
  notes was run locally.
- The GitLab CI example has not been run.
- Speed was measured only on SQLite.

## Waiting for the owner

- Keep or change the name, before going public ([findings](COMPETITIVE_ANALYSIS.md#name)).
- Approve making the repository public, and publishing to PyPI.

## Next steps

See [ROADMAP.md](ROADMAP.md) and the checklist in [releasing.md](releasing.md).
