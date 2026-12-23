"""Command line interface."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table as RichTable

from . import __version__
from .config import DEFAULT_CONFIG_NAME, Config, load_config, parse_config
from .core.generators import registry
from .core.graph import to_mermaid
from .core.planner import Plan
from .core.validate import Report
from .errors import ConfigError, SchemaVizError
from .export import FORMATS, dataset_metadata, plain
from .safety import require_writable
from .sdk import SchemaViz

app = typer.Typer(
    name="schemaviz",
    help="Generate realistic, relationally consistent test data from your database schema.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
out = Console()
err = Console(stderr=True)
_state = {"debug": False}

UrlOption = Annotated[
    str | None, typer.Option("--url", help="Database URL. Prefer --url-env when it has a password.")
]
UrlEnvOption = Annotated[
    str | None, typer.Option("--url-env", help="Environment variable that holds the URL.")
]
ConfigOption = Annotated[
    Path | None, typer.Option("--config", "-c", help=f"Configuration file [{DEFAULT_CONFIG_NAME}].")
]
SchemaOption = Annotated[str | None, typer.Option("--schema", help="Database schema to use.")]
ProfileOption = Annotated[
    str | None, typer.Option("--profile", help="Profile from the configuration.")
]
SeedOption = Annotated[int | None, typer.Option("--seed", help="Seed for reproducible data.")]
RowsOption = Annotated[
    int | None, typer.Option("--rows", min=0, help="Rows for tables without their own count.")
]
TableOption = Annotated[
    list[str] | None,
    typer.Option("--table", "-t", help="Only this table, as NAME or NAME=COUNT. Repeatable."),
]
PluginOption = Annotated[
    list[str] | None,
    typer.Option(
        "--plugin", help="Python module that registers custom generators. It is executed."
    ),
]
JsonOption = Annotated[bool, typer.Option("--json", help="Machine-readable output.")]


def _version(value: bool) -> None:
    if value:
        typer.echo(f"schemaviz {__version__}")
        raise typer.Exit


@app.callback()
def _main(
    debug: Annotated[bool, typer.Option("--debug", help="Show full tracebacks.")] = False,
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Show the version.")
    ] = False,
) -> None:
    _state["debug"] = debug


def _config(path: Path | None) -> Config:
    if path is not None:
        return load_config(path)
    default = Path(DEFAULT_CONFIG_NAME)
    return load_config(default) if default.exists() else Config()


def _open(
    url: str | None,
    url_env: str | None,
    config: Path | None,
    schema: str | None,
    *,
    profile: str | None = None,
    seed: int | None = None,
    rows: int | None = None,
    tables: list[str] | None = None,
    plugins: list[str] | None = None,
) -> SchemaViz:
    settings = _config(config)
    if profile:
        settings = settings.with_profile(profile)
    data = settings.model_dump(by_alias=True)
    if url_env:
        data["database"].update(url_env=url_env, url=None)
    if seed is not None:
        data["generation"]["seed"] = seed
    if rows is not None:
        data["generation"]["default_count"] = rows
    if tables:
        # Rules stay in place for every table, because parents may be pulled in.
        data["include"] = []
        for item in tables:
            name, has_count, count = item.partition("=")
            data["include"].append(name)
            if has_count:
                if not count.isdigit():
                    raise ConfigError(
                        f"Invalid --table '{item}'.", suggestion="Use NAME or NAME=COUNT."
                    )
                data["tables"].setdefault(name, {})["count"] = int(count)
    if plugins:
        sys.path.insert(0, str(Path.cwd()))
        for module in plugins:
            try:
                importlib.import_module(module)
            except ImportError as exc:
                raise ConfigError(f"Cannot import plugin '{module}': {exc}") from None
    return SchemaViz(url, parse_config(data, source="options"), schema=schema)


def _progress() -> Progress:
    return Progress(
        TextColumn("{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=err,
        transient=True,
    )


def _tracked(plan: Plan, bar: Progress) -> Callable[[str, int], None]:
    task = bar.add_task("rows", total=plan.total_rows)

    def advance(table: str, count: int) -> None:
        bar.update(task, advance=count, description=escape(table))

    return advance


def _show_issues(plan: Plan) -> None:
    styles = {"error": "bold red", "warning": "yellow", "info": "dim"}
    for issue in sorted(plan.issues, key=lambda i: ["error", "warning", "info"].index(i.severity)):
        where = escape(issue.table + (f".{issue.column}" if issue.column else ""))
        style = styles[issue.severity]
        out.print(f"[{style}]{issue.severity}[/{style}] {where}: {escape(issue.message)}")
        if issue.suggestion and issue.severity != "info":
            out.print(f"  [cyan]fix:[/cyan] {escape(issue.suggestion)}")


def _show_report(report: Report) -> None:
    table = RichTable("Table", "Rows", "Checks passed", "Violations", "Not checked")
    names = dict.fromkeys([*report.counts, *(r.table for r in report.results)])
    for name in names:
        mine = [r for r in report.results if r.table == name]
        table.add_row(
            escape(name),
            str(report.counts.get(name, "")),
            str(sum(r.passed for r in mine)),
            str(sum(r.violations for r in mine)),
            str(sum(not r.checked for r in mine)),
        )
    out.print(table)
    for item in report.failures:
        out.print(
            f"[bold red]failed[/bold red] {escape(item.table)}: {escape(item.rule)} "
            f"({item.violations} violations)"
        )
    for item in report.unchecked:
        out.print(f"[yellow]not checked[/yellow] {escape(item.table)}: {escape(item.rule)}")


@app.command()
def connect(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
) -> None:
    """Test a connection and show whether SchemaViz may write to it."""
    with _open(url, url_env, config, schema) as viz:
        version = viz.adapter.server_version()
        out.print(f"[green]Connected[/green] {escape(viz.target.describe())} (server {version})")
        try:
            require_writable(viz.assess(), viz.target)
            out.print("Writes: allowed, after you confirm the database name.")
        except SchemaVizError as exc:
            out.print(f"[yellow]Writes: refused.[/yellow] {escape(exc.message)}")
            if exc.suggestion:
                out.print(f"  [cyan]fix:[/cyan] {escape(exc.suggestion)}")
        out.print("Next: schemaviz inspect")


@app.command()
def inspect(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    columns: Annotated[bool, typer.Option("--columns", help="List every column.")] = False,
    mermaid: Annotated[
        bool, typer.Option("--mermaid", help="Print the relationships as a Mermaid diagram.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Show tables, constraints and relationships. Reads metadata only."""
    with _open(url, url_env, config, schema) as viz:
        found = viz.schema
        if mermaid:
            typer.echo(to_mermaid(found), nl=False)
            return
        if as_json:
            from dataclasses import asdict

            tables = {n: asdict(t) for n, t in found.tables.items()}
            typer.echo(
                json.dumps({"dialect": found.dialect, "tables": tables}, indent=2, default=str)
            )
            return
        out.print(escape(viz.target.describe()))
        if not found.tables:
            out.print("[yellow]No tables found.[/yellow] Check --schema.")
            return
        grid = RichTable("Table", "Columns", "Primary key", "References", "Unique", "Checks")
        for table in found.tables.values():
            links = [f"{', '.join(fk.columns)} → {fk.ref_table}" for fk in table.foreign_keys]
            grid.add_row(
                escape(table.name),
                str(len(table.columns)),
                escape(", ".join(table.primary_key)) or "[yellow]none[/yellow]",
                escape("\n".join(links)),
                escape(
                    "\n".join(
                        ", ".join(k.columns)
                        for k in table.all_unique_keys[bool(table.primary_key) :]
                    )
                ),
                str(len(table.checks)),
            )
        out.print(grid)
        if columns:
            for table in found.tables.values():
                detail = RichTable("Column", "Type", "Null", "Filled by", title=escape(table.name))
                for col in table.columns:
                    filled = (
                        "database"
                        if col.auto or col.generated
                        else "default"
                        if col.has_default
                        else ""
                    )
                    detail.add_row(
                        escape(col.name),
                        escape(col.type_name),
                        "yes" if col.nullable else "no",
                        filled,
                    )
                out.print(detail)
        for table in found.tables.values():
            for note in table.notes:
                out.print(f"[yellow]note[/yellow] {escape(table.name)}: {escape(note)}")
        for note in found.notes:
            out.print(f"[yellow]note[/yellow] {escape(note)}")


@app.command()
def init(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    schema: SchemaOption = None,
    path: Annotated[Path, typer.Option("--out", "-o", help="File to create.")] = Path(
        DEFAULT_CONFIG_NAME
    ),
    force: Annotated[bool, typer.Option("--force", help="Replace an existing file.")] = False,
) -> None:
    """Write a starter configuration based on the schema."""
    if path.exists() and not force:
        raise ConfigError(f"{path} already exists.", suggestion="Pass --force to replace it.")
    start = parse_config({"database": {"url_env": url_env or "DATABASE_URL"}})
    with SchemaViz(url, start, schema=schema) as viz:
        plan = viz.plan()
        database: dict[str, Any] = {"url_env": url_env or "DATABASE_URL"}
        if url:
            try:
                parse_config({"database": {"url": url}})
                database = {"url": url}
            except ConfigError:
                err.print(
                    "[yellow]The URL has a password and is not saved.[/yellow] Use DATABASE_URL."
                )
        if schema:
            database["schema"] = schema
        gen = plan.config.generation
        data = {
            "version": 1,
            "database": database,
            "generation": {
                "seed": 42,
                "locale": gen.locale,
                "start": gen.start.date().isoformat(),
                "end": gen.end.date().isoformat(),
            },
            "tables": {name: {"count": plan.tables[name].count} for name in plan.order},
            "profiles": {"small": {"scale": 0.1}, "large": {"scale": 10}},
        }
    text = (
        "# SchemaViz configuration. See docs/configuration.md for every option.\n"
        "# Columns are inferred. Add a rule only where you want something else, for example:\n"
        "#   tables:\n#     users:\n#       columns:\n"
        "#         status: { generator: choice, values: [active, inactive], weights: [9, 1] }\n"
    ) + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    path.write_text(text, encoding="utf-8")
    out.print(f"[green]Created[/green] {escape(str(path))}.")
    out.print("Next: schemaviz plan")


@app.command()
def plan(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    profile: ProfileOption = None,
    seed: SeedOption = None,
    rows: RowsOption = None,
    table: TableOption = None,
    plugin: PluginOption = None,
    columns: Annotated[bool, typer.Option("--columns", help="Explain every column.")] = False,
    as_json: JsonOption = False,
) -> None:
    """Show what would be generated, in which order, and what needs attention."""
    options = {"profile": profile, "seed": seed, "rows": rows, "tables": table, "plugins": plugin}
    with _open(url, url_env, config, schema, **options) as viz:  # type: ignore[arg-type]
        found = viz.plan()
        if as_json:
            from dataclasses import asdict

            data = {
                **dataset_metadata(found),
                "order": list(found.order),
                "cycles": [list(c) for c in found.cycles],
                "issues": [asdict(i) for i in found.issues],
            }
            typer.echo(json.dumps(data, indent=2))
        else:
            grid = RichTable(
                "#", "Table", "Rows", "After", title=f"Seed {found.config.generation.seed}"
            )
            for i, name in enumerate(found.order, 1):
                item = found.tables[name]
                parents = dict.fromkeys(
                    fk.ref_table
                    for fk in item.foreign_keys
                    if fk not in item.deferred and fk.ref_table != name
                )
                count = "existing" if item.use_existing else f"{item.count:,}"
                grid.add_row(str(i), escape(name), count, escape(", ".join(parents)))
            out.print(grid)
            size = found.estimated_bytes / 1024
            shown = f"{size / 1024:.1f} MB" if size > 1024 else f"{size:.0f} KB"
            out.print(f"{found.total_rows:,} rows, about {shown}.")
            if columns:
                for name in found.order:
                    detail = RichTable("Column", "Filled with", "Because of", title=escape(name))
                    for col in found.tables[name].columns.values():
                        filled = col.generator or col.role.replace("_", " ")
                        detail.add_row(escape(col.column.name), escape(filled), escape(col.source))
                    out.print(detail)
            _show_issues(found)
        if found.errors:
            raise typer.Exit(1)


@app.command()
def preview(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    profile: ProfileOption = None,
    seed: SeedOption = None,
    rows: RowsOption = None,
    table: TableOption = None,
    plugin: PluginOption = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Rows shown per table.")] = 5,
    as_json: JsonOption = False,
) -> None:
    """Show sample rows without writing anything."""
    options = {"profile": profile, "seed": seed, "rows": rows, "tables": table, "plugins": plugin}
    with _open(url, url_env, config, schema, **options) as viz:  # type: ignore[arg-type]
        samples = viz.preview(limit)
        if as_json:
            data = {
                t: [{k: plain(v) for k, v in r.items()} for r in rs] for t, rs in samples.items()
            }
            typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
            return
        for name, items in samples.items():
            grid = RichTable(title=escape(name), title_justify="left")
            for column in items[0] if items else []:
                grid.add_column(escape(column), overflow="ellipsis", no_wrap=True, max_width=28)
            for row in items:
                grid.add_row(
                    *(
                        "[dim]NULL[/dim]" if v is None else escape(str(plain(v)))
                        for v in row.values()
                    )
                )
            out.print(grid)
        out.print("Nothing was written. Database-generated keys are shown as they count up from 1.")


@app.command()
def generate(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    profile: ProfileOption = None,
    seed: SeedOption = None,
    rows: RowsOption = None,
    table: TableOption = None,
    plugin: PluginOption = None,
    format_: Annotated[
        str, typer.Option("--format", "-f", help=f"One of {', '.join(FORMATS)}.")
    ] = "json",
    out_dir: Annotated[Path, typer.Option("--out", "-o", help="Output directory.")] = Path(
        "schemaviz-data"
    ),
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Replace earlier output.")] = False,
) -> None:
    """Write a validated dataset to files. The database is not changed."""
    options = {"profile": profile, "seed": seed, "rows": rows, "tables": table, "plugins": plugin}
    with _open(url, url_env, config, schema, **options) as viz:  # type: ignore[arg-type]
        with _progress() as bar:
            report = viz.generate(
                out_dir, format=format_, overwrite=overwrite, progress=_tracked(viz.plan(), bar)
            )
        _show_report(report)
        out.print(
            f"[green]Wrote[/green] {sum(report.counts.values()):,} rows to {escape(str(out_dir))}"
        )


@app.command()
def apply(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    profile: ProfileOption = None,
    seed: SeedOption = None,
    rows: RowsOption = None,
    table: TableOption = None,
    plugin: PluginOption = None,
    confirm: Annotated[
        str | None,
        typer.Option("--confirm", help="Name of the target database, instead of the prompt."),
    ] = None,
    allow_host: Annotated[
        list[str] | None, typer.Option("--allow-host", help="Remote development or test host.")
    ] = None,
) -> None:
    """Insert a dataset into a development or test database, in one transaction."""
    options = {"profile": profile, "seed": seed, "rows": rows, "tables": table, "plugins": plugin}
    with _open(url, url_env, config, schema, **options) as viz:  # type: ignore[arg-type]
        viz.config.safety.allowed_hosts.extend(allow_host or [])
        require_writable(viz.assess(), viz.target)
        found = viz.plan()
        out.print(f"Target: [bold]{escape(viz.target.describe())}[/bold]")
        grid = RichTable("Table", "New rows")
        for name in found.order:
            if not found.tables[name].use_existing:
                grid.add_row(escape(name), f"{found.tables[name].count:,}")
        out.print(grid)
        _show_issues(found)
        found.raise_for_errors()
        if confirm is None:
            if not sys.stdin.isatty():
                raise ConfigError(
                    "No terminal to ask for confirmation.",
                    suggestion=f"Pass --confirm {viz.target.database} to write to that database.",
                )
            confirm = typer.prompt(
                f"Type the database name ({viz.target.database}) to insert these rows"
            )
        with _progress() as bar:
            result = viz.apply(confirm=confirm, progress=_tracked(found, bar))
        out.print(
            f"[green]Committed[/green] {sum(result.inserted.values()):,} rows "
            f"in {len(result.inserted)} tables. Existing rows were not changed."
        )
        out.print("Next: schemaviz verify")


@app.command()
def verify(
    url: UrlOption = None,
    url_env: UrlEnvOption = None,
    config: ConfigOption = None,
    schema: SchemaOption = None,
    expect: Annotated[
        list[str] | None, typer.Option("--expect", help="Minimum rows, as TABLE=COUNT. Repeatable.")
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """Check row counts and every constraint in the database. Read-only."""
    expected = {}
    for item in expect or []:
        name, _, count = item.partition("=")
        if not count.isdigit():
            raise ConfigError(f"Invalid --expect '{item}'.", suggestion="Use TABLE=COUNT.")
        expected[name] = int(count)
    with _open(url, url_env, config, schema) as viz:
        for name in expected:
            if name not in viz.schema.tables:
                raise ConfigError(f"Unknown table '{name}' in --expect.")
        report = viz.verify(expected)
        if as_json:
            typer.echo(json.dumps(report.as_dict(), indent=2))
        else:
            _show_report(report)
            if report.ok:
                out.print("[green]No violations found.[/green]")
        if not report.ok:
            raise typer.Exit(1)


@app.command()
def ui(
    port: Annotated[int, typer.Option("--port", min=0, max=65535, help="0 picks a free port.")] = 0,
    browser: Annotated[
        bool, typer.Option("--browser/--no-browser", help="Open the default browser.")
    ] = True,
) -> None:
    """Open the graphical interface. It runs on this machine only."""
    from .gui import serve

    def announce(url: str) -> None:
        typer.echo(f"SchemaViz is running at {url}")
        typer.echo("Keep this address private. Press Ctrl+C to stop.")

    try:
        serve(port, open_browser=browser, announce=announce)
    except OSError as exc:
        raise ConfigError(
            f"Port {port} is not available: {exc.strerror}", suggestion="Use another --port."
        ) from None


@app.command()
def generators(plugin: PluginOption = None) -> None:
    """List the available value generators and their parameters."""
    for module in plugin or []:
        sys.path.insert(0, str(Path.cwd()))
        importlib.import_module(module)
    grid = RichTable("Generator", "Parameters", "Produces")
    for name in registry.names():
        spec = registry.spec(name)
        params = [f"{p}*" if p in spec.required else p for p in spec.params]
        grid.add_row(name, ", ".join(params), escape(spec.doc))
    grid.add_row("default", "", "Leave the column to its database default.")
    grid.add_row("reference", "distribution", "A parent row: uniform, even or skewed.")
    out.print(grid)
    out.print("* required")


def main() -> None:
    """Entry point: turns expected errors into short messages."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        app()
    except SchemaVizError as exc:
        if _state["debug"]:
            raise
        err.print(f"[bold red]Error:[/bold red] {escape(exc.message)}", highlight=False)
        if exc.suggestion:
            err.print(f"[cyan]Fix:[/cyan] {escape(exc.suggestion)}", highlight=False)
        sys.exit(1)
    except KeyboardInterrupt:
        err.print("Interrupted. Open transactions were rolled back and partial files removed.")
        sys.exit(130)


if __name__ == "__main__":
    main()
