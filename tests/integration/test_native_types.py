"""Types and features that exist in one engine only, written in its own SQL."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from schemaviz import SchemaViz

POSTGRES = """
CREATE TYPE mood AS ENUM ('happy', 'it''s fine', 'sad');
CREATE DOMAIN positive AS integer CHECK (VALUE > 0);
CREATE TABLE parent (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  counter serial,
  external_id uuid NOT NULL UNIQUE,
  token uuid NOT NULL DEFAULT gen_random_uuid(),
  feeling mood NOT NULL,
  amount positive NOT NULL,
  data jsonb NOT NULL,
  happened_at timestamptz NOT NULL,
  tags text[],
  address inet,
  duration interval,
  small smallint NOT NULL,
  price money NOT NULL,
  ratio real NOT NULL,
  free_number numeric NOT NULL,
  raw bytea NOT NULL,
  opens time NOT NULL,
  code char(3) NOT NULL,
  double_amount integer GENERATED ALWAYS AS (amount * 2) STORED
);
CREATE TABLE child (
  parent_id bigint NOT NULL REFERENCES parent ON DELETE CASCADE,
  line smallint NOT NULL,
  label varchar(8) CHECK (char_length(label) BETWEEN 4 AND 8),
  begins date NOT NULL, ends date NOT NULL,
  PRIMARY KEY (parent_id, line),
  CHECK (ends > begins)
);
CREATE UNIQUE INDEX child_label ON child (label) WHERE label IS NOT NULL
"""
MYSQL = """
CREATE TABLE parent (
  id bigint unsigned AUTO_INCREMENT PRIMARY KEY,
  feeling enum('happy','it''s fine','sad') NOT NULL,
  flags set('a','b'),
  data json NOT NULL,
  happened_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  precise datetime(6) NOT NULL,
  built year,
  active tinyint(1) NOT NULL,
  tiny tinyint unsigned NOT NULL,
  small smallint NOT NULL,
  ratio double NOT NULL,
  price decimal(8,2) unsigned NOT NULL,
  raw binary(16) NOT NULL,
  body mediumtext NOT NULL,
  opens time NOT NULL,
  doubled int GENERATED ALWAYS AS (small * 2) STORED
) ENGINE=InnoDB;
CREATE TABLE child (
  parent_id bigint unsigned NOT NULL,
  line smallint unsigned NOT NULL,
  label varchar(8) CHECK (char_length(label) BETWEEN 4 AND 8),
  begins date NOT NULL, ends date NOT NULL,
  PRIMARY KEY (parent_id, line),
  UNIQUE KEY label_key (label),
  FOREIGN KEY (parent_id) REFERENCES parent (id),
  CHECK (ends > begins)
) ENGINE=InnoDB
"""
MSSQL = """
CREATE TABLE parent (
  id bigint IDENTITY(100, 5) PRIMARY KEY,
  external_id uniqueidentifier NOT NULL UNIQUE,
  feeling nvarchar(20) NOT NULL CHECK (feeling IN (N'happy', N'it''s fine')),
  happened_at datetimeoffset NOT NULL,
  precise datetime2 NOT NULL,
  legacy datetime NOT NULL,
  active bit NOT NULL,
  tiny tinyint NOT NULL,
  price money NOT NULL,
  body nvarchar(max) NOT NULL,
  raw varbinary(16) NOT NULL,
  opens time NOT NULL,
  doc xml,
  version rowversion,
  doubled AS (tiny * 2)
);
CREATE TABLE child (
  parent_id bigint NOT NULL REFERENCES parent (id),
  line smallint NOT NULL,
  label varchar(8) CHECK (len(label) BETWEEN 4 AND 8),
  begins date NOT NULL, ends date NOT NULL,
  PRIMARY KEY (parent_id, line),
  CONSTRAINT label_key UNIQUE (label),
  CHECK (ends > begins)
)
"""
SQLITE = """
CREATE TABLE parent (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  external_id CHAR(36) NOT NULL UNIQUE,
  data JSON NOT NULL,
  happened_at DATETIME NOT NULL,
  active BOOLEAN NOT NULL,
  price REAL NOT NULL,
  raw BLOB NOT NULL,
  opens TIME NOT NULL
) STRICT_PLACEHOLDER;
CREATE TABLE child (
  parent_id INTEGER NOT NULL REFERENCES parent,
  line INTEGER NOT NULL,
  label VARCHAR(8) CHECK (length(label) BETWEEN 4 AND 8) UNIQUE,
  begins DATE NOT NULL, ends DATE NOT NULL,
  PRIMARY KEY (parent_id, line),
  CHECK (ends > begins)
)
""".replace(" STRICT_PLACEHOLDER", "")
DDL = {"postgresql": POSTGRES, "mysql": MYSQL, "mariadb": MYSQL, "mssql": MSSQL, "sqlite": SQLITE}


def run_script(engine: sa.Engine, script: str) -> None:
    raw = engine.raw_connection()
    try:
        cursor = raw.cursor()
        for statement in script.split(";\n"):
            code = "\n".join(x for x in statement.splitlines() if not x.startswith("--")).strip()
            if code:
                cursor.execute(code.replace("%", "%%") if engine.dialect.name == "mssql" else code)
        raw.commit()
    finally:
        raw.close()


def test_native_types_survive_insert_and_export(database: sa.URL, tmp_path) -> None:
    dialect = database.get_backend_name()
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    run_script(engine, DDL[dialect])
    url = database.render_as_string(hide_password=False)
    with SchemaViz(url, {"generation": {"default_count": 60, "seed": 4}}) as viz:
        plan = viz.plan()
        assert not plan.errors, plan.errors
        assert len(viz.schema.table("child").checks) == 2, "a constraint was overlooked"
        assert any("label" in k.columns for k in viz.schema.table("child").unique_keys)
        # The script needs empty tables, so load it first; the direct insert then appends.
        viz.generate(tmp_path / "sql", format="sql")
        viz.generate(tmp_path / "json", format="json")
        run_script(engine, (tmp_path / "sql" / "data.sql").read_text(encoding="utf-8"))
        assert viz.verify({"parent": 60, "child": 60}).ok
    with SchemaViz(url, {"generation": {"default_count": 60, "seed": 5}}) as viz:
        viz.apply(confirm=viz.target.database)
        report = viz.verify({"parent": 120, "child": 120})
        assert report.ok, report.failures
        assert not report.unchecked, report.unchecked
    engine.dispose()


def test_timestamps_with_time_zone_do_not_depend_on_the_session(database: sa.URL) -> None:
    if database.get_backend_name() != "postgresql":
        pytest.skip("PostgreSQL only")
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    run_script(engine, "CREATE TABLE t (id int PRIMARY KEY, created_at timestamptz NOT NULL)")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ALTER DATABASE {database.database} SET timezone TO 'Asia/Jakarta'"
        )
    with SchemaViz(database.render_as_string(hide_password=False)) as viz:
        expected = [r["created_at"] for r in viz.preview(100)["t"]]
        viz.apply(confirm=viz.target.database)
    with engine.connect() as connection:
        stored = list(connection.scalars(sa.text("SELECT created_at FROM t ORDER BY id")))
    assert stored == expected
    engine.dispose()
