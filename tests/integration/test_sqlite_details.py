from __future__ import annotations

import json
import sqlite3

import pytest
from typer.testing import CliRunner

from schemaviz import SchemaViz, cli
from schemaviz.errors import (
    ConfigError,
    ConnectionFailedError,
    PlanError,
    SafetyError,
    SchemaVizError,
)

runner = CliRunner()


def rows(url: str, sql: str) -> list[tuple]:
    connection = sqlite3.connect(url.removeprefix("sqlite:///"))
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_mandatory_cycle_is_checked_at_commit(make_db, tmp_path) -> None:
    url = make_db(
        """CREATE TABLE a (code INT PRIMARY KEY, b_code INT NOT NULL
             REFERENCES b(code));
           CREATE TABLE b (code INT PRIMARY KEY, a_code INT NOT NULL REFERENCES a(code));"""
    )
    with SchemaViz(url) as viz:
        viz.generate(tmp_path / "o", format="sql")
        viz.apply(confirm="dev.db")
        viz_ok = viz.verify()
    assert viz_ok.ok
    assert rows(url, "SELECT count(*) FROM a") == [(100,)]


def test_application_assigned_keys_continue_after_existing_rows(make_db) -> None:
    url = make_db("CREATE TABLE t (code INT PRIMARY KEY, n INT); INSERT INTO t VALUES (500, 1);")
    with SchemaViz(url) as viz:
        viz.apply(confirm="dev.db")
    assert rows(url, "SELECT min(code), max(code) FROM t WHERE code > 500") == [(501, 600)]


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TABLE t (code INT PRIMARY KEY)",
        "CREATE TABLE t (code INTEGER PRIMARY KEY) WITHOUT ROWID",
        "CREATE TABLE t (code BIGINT NOT NULL PRIMARY KEY)",
    ],
)
def test_keys_that_sqlite_does_not_assign_are_never_null(make_db, ddl: str) -> None:
    """Regression: INT PRIMARY KEY is not a rowid alias, and SQLite stored NULL keys."""
    url = make_db(ddl)
    with SchemaViz(url) as viz:
        viz.apply(confirm="dev.db")
    assert rows(url, "SELECT count(DISTINCT code) FROM t") == [(100,)]


def test_constraints_are_found_however_they_are_written(make_db) -> None:
    """Regression: inline UNIQUE after VARCHAR(n) was missed, so duplicates were generated."""
    url = make_db(
        """CREATE TABLE t (id INTEGER PRIMARY KEY, a VARCHAR(9) NOT NULL UNIQUE, b NUMERIC(5,2) UNIQUE,
             c INT, d INT, /* CHECK (c > 99) */ "check" TEXT DEFAULT 'CHECK (c > 98)',
             CONSTRAINT both UNIQUE (c, d), CHECK (c > 0), CONSTRAINT named CHECK ((d) IN (1,2,3)));
           CREATE UNIQUE INDEX lowered ON t (lower(a));
           CREATE UNIQUE INDEX some ON t (d) WHERE c > 5;"""
    )
    with SchemaViz(url) as viz:
        table = viz.schema.table("t")
    assert {k.columns for k in table.unique_keys} == {("a",), ("b",), ("c", "d"), ("d",)}
    assert [(c.name, c.sql) for c in table.checks] == [(None, "c > 0"), ("named", "(d) IN (1,2,3)")]
    assert any("lowered" in n for n in table.notes)
    assert any("some" in n for n in table.notes)


def test_odd_identifiers_are_quoted(make_db, tmp_path) -> None:
    url = make_db(
        'CREATE TABLE "we""ird; DROP TABLE x" ("select" INTEGER PRIMARY KEY, "a b%(c)s:d" TEXT NOT NULL);'
        "CREATE TABLE x (id INTEGER PRIMARY KEY);"
    )
    with SchemaViz(url) as viz:
        viz.generate(tmp_path / "o", format="sql")
        viz.generate(tmp_path / "c", format="csv")
        viz.apply(confirm="dev.db")
        assert viz.verify().ok
    assert rows(url, 'SELECT count(*) FROM "we""ird; DROP TABLE x"') == [(100,)]


def test_text_dates_and_untyped_affinity(make_db) -> None:
    url = make_db(
        "CREATE TABLE t (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
    )
    with SchemaViz(url) as viz:
        viz.apply(confirm="dev.db")
    assert rows(
        url, "SELECT count(*) FROM t WHERE updated_at < created_at OR created_at NOT LIKE '20%'"
    ) == [(0,)]


def test_generated_columns_and_triggers(make_db) -> None:
    url = make_db(
        """CREATE TABLE t (id INTEGER PRIMARY KEY, qty INT NOT NULL,
             twice INT GENERATED ALWAYS AS (qty * 2) STORED);
           CREATE TRIGGER tr AFTER INSERT ON t BEGIN SELECT 1; END;"""
    )
    with SchemaViz(url) as viz:
        assert any("trigger" in i.message for i in viz.plan().issues)
        viz.apply(confirm="dev.db")
    assert rows(url, "SELECT count(*) FROM t WHERE twice = qty * 2") == [(100,)]


def test_table_with_only_a_generated_key(make_db) -> None:
    url = make_db("CREATE TABLE t (id INTEGER PRIMARY KEY);"
                  "CREATE TABLE u (id INTEGER PRIMARY KEY, t_id INT NOT NULL REFERENCES t(id));")  # fmt: skip
    with SchemaViz(url) as viz:
        viz.apply(confirm="dev.db")
        assert viz.verify().ok
    assert rows(url, "SELECT count(*) FROM t") == [(100,)]


def test_missing_file_is_not_created(tmp_path) -> None:
    path = tmp_path / "missing.db"
    with (
        SchemaViz(f"sqlite:///{path.as_posix()}") as viz,
        pytest.raises(ConnectionFailedError, match="not found"),
    ):
        _ = viz.schema
    assert not path.exists()


def test_excluded_parent_is_an_error(shop) -> None:
    with SchemaViz(shop, {"exclude": ["users"]}) as viz, pytest.raises(PlanError, match="users"):
        viz.plan().raise_for_errors()


def test_production_file_is_refused(make_db) -> None:
    url = make_db("CREATE TABLE t (id INTEGER PRIMARY KEY)", name="production.db")
    with SchemaViz(url) as viz, pytest.raises(SafetyError):
        viz.apply(confirm="production.db")
    assert rows(url, "SELECT count(*) FROM t") == [(0,)]


# -- files -------------------------------------------------------------------


def test_output_is_byte_identical_for_a_seed(shop, tmp_path) -> None:
    for name in ("one", "two"):
        with SchemaViz(shop, {"generation": {"seed": 3}}) as viz:
            viz.generate(tmp_path / name)
    for path in (tmp_path / "one").iterdir():
        assert path.read_bytes() == (tmp_path / "two" / path.name).read_bytes()
    manifest = json.loads((tmp_path / "one" / "manifest.json").read_text())
    assert manifest["seed"] == 3
    assert manifest["synthetic"] is True
    assert manifest["validation"]["ok"] is True


def test_existing_output_is_kept(shop, tmp_path) -> None:
    with SchemaViz(shop) as viz:
        viz.generate(tmp_path / "o")
        with pytest.raises(ConfigError, match="already contains"):
            viz.generate(tmp_path / "o")
        viz.generate(tmp_path / "o", overwrite=True)


def test_invalid_dataset_leaves_no_files(shop, tmp_path) -> None:
    config = {
        "tables": {"orders": {"columns": {"user_id": {"generator": "constant", "value": 9999}}}}
    }
    with SchemaViz(shop, config) as viz, pytest.raises(SchemaVizError, match="failed validation"):
        viz.generate(tmp_path / "o")
    assert list((tmp_path / "o").iterdir()) == []


# -- command line ------------------------------------------------------------


def call(*args: str):
    return runner.invoke(cli.app, list(args))


def test_cli_workflow(shop, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", shop)
    assert "Connected" in call("connect").output
    assert "erDiagram" in call("inspect", "--mermaid").output
    assert json.loads(call("inspect", "--json").output)["dialect"] == "sqlite"
    assert call("init").exit_code == 0
    assert (tmp_path / "schemaviz.yaml").exists()
    planned = json.loads(call("plan", "--profile", "small", "--json").output)
    assert planned["row_counts"]["users"] == 10
    assert "users" in call("preview", "-n", "2").output
    assert call("generate", "-f", "csv", "-o", "out").exit_code == 0
    assert call("apply", "--confirm", "dev.db").exit_code == 0
    assert call("verify", "--expect", "users=100").exit_code == 0
    assert call("verify", "--expect", "users=101").exit_code == 1


def test_cli_apply_never_guesses_without_a_terminal(shop) -> None:
    result = call("apply", "--url", shop)
    assert result.exit_code != 0
    assert rows(shop, "SELECT count(*) FROM users") == [(0,)]


def test_cli_table_selection_adds_required_parents(shop) -> None:
    planned = json.loads(call("plan", "--url", shop, "-t", "payments=5", "--json").output)
    assert planned["row_counts"]["payments"] == 5
    assert {"orders", "users", "stores", "regions"} <= set(planned["row_counts"])
    assert "products" not in planned["row_counts"]


def test_cli_table_selection_keeps_the_rules_of_parents(shop, tmp_path) -> None:
    """Regression: --table dropped the configured count of tables added as parents."""
    (tmp_path / "schemaviz.yaml").write_text("tables: {orders: {count: 300}, products: {count: 9}}")
    planned = json.loads(call("plan", "--url", shop, "-t", "payments=250", "--json").output)
    assert planned["row_counts"]["orders"] == 300
    assert planned["row_counts"]["payments"] == 250
    assert "products" not in planned["row_counts"]


def test_main_prints_a_fix_instead_of_a_traceback(monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.argv", ["schemaviz", "inspect"])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    text = capsys.readouterr().err
    assert caught.value.code == 1
    assert "DATABASE_URL is not set" in text
    assert "Fix:" in text
    assert "Traceback" not in text


def test_cli_plugin(shop, tmp_path) -> None:
    (tmp_path / "my_gens.py").write_text(
        "from schemaviz import generator\n"
        "@generator('shouty')\n"
        "def shouty(ctx):\n    '''Loud.'''\n    return lambda row: 'LOUD'\n"
    )
    (tmp_path / "schemaviz.yaml").write_text(
        "tables: {products: {columns: {name: {generator: shouty}}}}"
    )
    result = call("preview", "--url", shop, "--plugin", "my_gens", "--json")
    assert {r["name"] for r in json.loads(result.output)["products"]} == {"LOUD"}
