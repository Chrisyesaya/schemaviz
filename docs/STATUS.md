# Status

Updated 2026-12-23. Read this first when you resume work.

## State

Release candidate for 0.1.0 on `main`. The repository is private and nothing is published.

- Command line, Python SDK and graphical interface work and share one engine.
- CI covers Python 3.10 to 3.14 on Linux, 3.12 on Windows and macOS, real PostgreSQL 14 and 17,
  MySQL 8.4, MariaDB 11.4 and SQL Server 2022 servers, the interface in Chromium, the built wheel in a
  clean environment, and the Docker example.
- Evidence for each requirement is in the [PRD](PRD.md#requirements-and-evidence).

## Not verified

- The GitLab CI example has not been run.
- Creating the draft release needs a version tag, so only the rest of the release workflow has run.
- The interface was tested in Chromium and Edge, not in Firefox or Safari.
- No user outside the project has tried it yet.

## Waiting for the owner

- Accept that commits before the interface work contain a personal email address, or approve rewriting
  history before the repository becomes public.
- Approve the tag `v0.1.0`, making the repository public, and publishing to PyPI.

## Next steps

See [ROADMAP.md](ROADMAP.md) and the checklist in [releasing.md](releasing.md).
