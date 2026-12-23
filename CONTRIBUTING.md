# Contributing

Thank you for helping. You do not need to know the whole code base: most changes touch one module.

## Set up

You need Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-extras
uv run pytest -n auto
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

SQLite tests always run. PostgreSQL tests start a private server from a Python package, so you do
not need to install one. The other engines are skipped unless you point a variable at a
**disposable** server whose database name contains `test`:

```bash
docker run -d -p 3306:3306 -e MYSQL_ROOT_PASSWORD=Test-only-1 -e MYSQL_DATABASE=schemaviz_test mysql:8.4
export SCHEMAVIZ_TEST_MYSQL='mysql+pymysql://root:Test-only-1@127.0.0.1:3306/schemaviz_test'
uv run pytest tests/integration -m mysql
```

The variables are `SCHEMAVIZ_TEST_POSTGRES`, `_MYSQL`, `_MARIADB` and `_MSSQL`.

On Windows, a very deep checkout path can exceed the length limit for DLLs. If imports fail with
"The filename or extension is too long", use a shorter path or set `UV_PROJECT_ENVIRONMENT`.

Tests of the graphical interface need a browser: run `uv run playwright install chromium` once, or set
`SCHEMAVIZ_TEST_BROWSER=msedge` or `chrome` to use an installed one. Then run
`uv run pytest tests/gui`. The interface has no build step; edit `src/schemaviz/gui/static` and reload.

## Where things are

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the map. Good places to start:

- **Recognize a column name:** add a line to `_RULES` in `src/schemaviz/core/infer.py`.
- **Add a generator:** write a function in `src/schemaviz/core/generators.py`. Its first docstring
  line becomes its help text, and a test runs every generator automatically.
- **Add places for a locale:** extend `_OTHERS` in `src/schemaviz/core/pools.py`.
- **Understand another CHECK form:** extend `src/schemaviz/core/checks.py`. Never use `eval`.

## Rules

- After changing a command, run `uv run python scripts/cli_reference.py`. After changing the interface,
  run `uv run python scripts/gui_screenshots.py`.
- Fix a bug together with a regression test. Do not weaken a test to make it pass.
- Say so when a constraint cannot be understood. A silent guess is a bug.
- `core/` must not import a database driver or SQLAlchemy.
- Changing what a seed produces is allowed before 1.0, but note it in the changelog.
- Use [conventional commits](https://www.conventionalcommits.org/), for example
  `fix(sqlite): read inline UNIQUE from the catalog`.
- Do not copy code from tools with incompatible licenses. Several similar projects use the AGPL.
