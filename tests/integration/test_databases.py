"""The same workflow and the same difficult schema on every supported engine."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy import Column as C
from sqlalchemy import ForeignKey as FK
from sqlalchemy import ForeignKeyConstraint, Integer, MetaData, Numeric, String, UniqueConstraint

from schemaviz import SchemaViz
from schemaviz.errors import ApplyError, SafetyError

CONFIG = {
    "generation": {"seed": 11, "batch_size": 64, "default_count": 150},
    "tables": {
        "tenants": {"count": 6},
        "payments": {"columns": {"amount": {"generator": "from_parent", "column": "total_amount"}}},
    },
}


def difficult_schema() -> MetaData:
    m = MetaData()
    sa.Table(
        "tenants", m, C("id", Integer, primary_key=True), C("name", String(80), nullable=False)
    )
    sa.Table(
        "users", m,
        C("id", Integer, primary_key=True),
        C("tenant_id", Integer, FK("tenants.id"), nullable=False),
        C("email", String(120), nullable=False, unique=True),
        C("first_name", String(50), nullable=False),
        C("status", String(10), nullable=False),
        C("age", Integer),
        C("is_active", sa.Boolean, nullable=False),
        C("manager_id", Integer, FK("users.id")),
        C("created_at", sa.DateTime, nullable=False),
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_status"),
        sa.CheckConstraint("age >= 18 AND age <= 99", name="ck_age"),
    )  # fmt: skip
    sa.Table(
        "teams", m,
        C("id", Integer, primary_key=True),
        C("name", String(60), nullable=False),
        C("lead_id", Integer, FK("members.id", use_alter=True, name="fk_lead")),
    )  # fmt: skip
    sa.Table(
        "members", m,
        C("id", Integer, primary_key=True),
        C("team_id", Integer, FK("teams.id"), nullable=False),
        C("full_name", String(100), nullable=False),
    )  # fmt: skip
    sa.Table(
        "regions", m,
        C("country_code", String(2), primary_key=True),
        C("region_code", String(6), primary_key=True),
        C("notes", sa.Text),
    )  # fmt: skip
    sa.Table(
        "orders", m,
        C("id", Integer, primary_key=True),
        C("tenant_id", Integer, nullable=False),
        C("user_id", Integer, nullable=False),
        C("country_code", String(2)),
        C("region_code", String(6)),
        C("total_amount", Numeric(10, 2), nullable=False),
        C("created_at", sa.DateTime, nullable=False),
        C("shipped_at", sa.DateTime),
        C("extra", String(20), server_default="none"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
        ForeignKeyConstraint(["country_code", "region_code"], ["regions.country_code", "regions.region_code"]),
        sa.CheckConstraint("total_amount > 0", name="ck_total"),
        sa.CheckConstraint("shipped_at IS NULL OR shipped_at >= created_at", name="ck_shipped"),
    )  # fmt: skip
    sa.Table(
        "payments", m,
        C("id", sa.Uuid, primary_key=True),
        C("order_id", Integer, FK("orders.id"), nullable=False, unique=True),
        C("amount", Numeric(10, 2), nullable=False),
        C("paid_on", sa.Date, nullable=False),
    )  # fmt: skip
    sa.Table(
        "user_regions", m,
        C("user_id", Integer, FK("users.id"), primary_key=True, autoincrement=False),
        C("country_code", String(2), primary_key=True),
        C("region_code", String(6), primary_key=True),
        ForeignKeyConstraint(["country_code", "region_code"], ["regions.country_code", "regions.region_code"]),
    )  # fmt: skip
    return m


@pytest.fixture
def ready(database: sa.URL):
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    metadata = difficult_schema()
    metadata.create_all(engine)
    yield database.render_as_string(hide_password=False), engine, metadata
    engine.dispose()


def total(engine: sa.Engine, metadata: MetaData) -> int:
    with engine.connect() as connection:
        return sum(
            connection.scalar(sa.select(sa.func.count()).select_from(t)) or 0
            for t in metadata.tables.values()
        )


def database_name(viz: SchemaViz) -> str:
    return viz.target.database


def test_full_workflow(ready, tmp_path) -> None:
    url, engine, metadata = ready
    with SchemaViz(url, CONFIG) as viz:
        found = viz.schema
        assert set(found.tables) == set(metadata.tables)
        assert found.table("orders").foreign_keys
        assert len(found.table("users").checks) >= 2
        assert found.table("users").column("id").auto
        assert not viz.plan().errors
        assert len(viz.preview(3)["users"]) == 3
        assert viz.generate(tmp_path / "out", format="csv").ok
        assert total(engine, metadata) == 0, "inspection, preview and generate must not write"

        result = viz.apply(confirm=database_name(viz))
        assert sum(result.inserted.values()) == total(engine, metadata) == viz.plan().total_rows
        report = viz.verify({"users": 150})
        assert report.ok, report.failures
        assert not report.unchecked, report.unchecked

    # Relationships between columns survive the trip through the database.
    orders, users, payments = (metadata.tables[n] for n in ("orders", "users", "payments"))
    with engine.connect() as connection:
        early = sa.select(sa.func.count()).select_from(
            orders.join(users, orders.c.user_id == users.c.id)
        )
        assert connection.scalar(early.where(orders.c.created_at < users.c.created_at)) == 0
        joined = payments.join(orders, payments.c.order_id == orders.c.id)
        wrong = sa.select(sa.func.count()).select_from(joined)
        assert connection.scalar(wrong.where(payments.c.amount != orders.c.total_amount)) == 0
        teams = metadata.tables["teams"]
        linked = sa.select(sa.func.count()).select_from(teams).where(teams.c.lead_id.is_not(None))
        assert connection.scalar(linked) > 0
        # A column with a plain default is left to the database.
        assert set(connection.scalars(sa.select(orders.c.extra))) == {"none"}


def test_second_run_appends_and_the_application_can_still_insert(ready) -> None:
    url, engine, metadata = ready
    for seed in (1, 2):
        config = {**CONFIG, "generation": {**CONFIG["generation"], "seed": seed}}
        with SchemaViz(url, config) as viz:
            viz.apply(confirm=database_name(viz))
    with SchemaViz(url, CONFIG) as viz:
        assert viz.verify({"users": 300}).ok
    # Generated keys must not collide with what sequences hand out next.
    with engine.begin() as connection:
        connection.execute(sa.insert(metadata.tables["tenants"]).values(name="From the app"))


def test_failure_rolls_back_every_table(ready) -> None:
    url, engine, metadata = ready
    with engine.begin() as connection:
        connection.execute(sa.insert(metadata.tables["tenants"]).values(name="kept"))
    with SchemaViz(url, CONFIG) as viz:
        viz.apply(confirm=database_name(viz))
    before = total(engine, metadata)
    # The same seed repeats unique values, which the database rejects midway.
    with SchemaViz(url, CONFIG) as viz, pytest.raises(ApplyError, match="rolled back"):
        viz.apply(confirm=database_name(viz))
    assert total(engine, metadata) == before


def test_sql_export_loads_and_leaves_sequences_usable(ready, tmp_path) -> None:
    url, engine, metadata = ready
    with SchemaViz(url, CONFIG) as viz:
        viz.generate(tmp_path / "sql", format="sql")
        script = (tmp_path / "sql" / "data.sql").read_text(encoding="utf-8")
        raw = engine.raw_connection()
        try:
            if engine.dialect.name == "sqlite":
                raw.driver_connection.executescript(script)
            else:
                cursor = raw.cursor()
                for statement in script.split(";\n"):
                    code = "\n".join(x for x in statement.splitlines() if not x.startswith("--"))
                    if code.strip():
                        cursor.execute(
                            code.replace("%", "%%") if engine.dialect.name == "mssql" else code
                        )
                raw.commit()
        finally:
            raw.close()
        assert total(engine, metadata) == viz.plan().total_rows
        report = viz.verify()
        assert report.ok, report.failures
    with engine.begin() as connection:
        connection.execute(sa.insert(metadata.tables["tenants"]).values(name="From the app"))


def test_existing_rows_can_be_referenced(ready) -> None:
    url, engine, metadata = ready
    with engine.begin() as connection:
        connection.execute(sa.insert(metadata.tables["tenants"]), [{"name": "a"}, {"name": "b"}])
    config = {
        "include": "listed",
        "tables": {"tenants": {"use_existing": True}, "users": {"count": 20}},
    }
    with SchemaViz(url, config) as viz:
        result = viz.apply(confirm=database_name(viz))
        assert result.inserted == {"users": 20}
        assert viz.verify().ok


def test_keys_stay_correct_while_another_session_inserts(ready) -> None:
    """MySQL and MariaDB read generated keys back, so foreign rows must not slip in."""
    url, engine, metadata = ready
    if engine.dialect.name not in {"mysql", "mariadb"}:
        pytest.skip("other engines return the keys with the insert")
    users, orders = metadata.tables["users"], metadata.tables["orders"]

    def interfere(table: str, _rows: int) -> None:
        with engine.begin() as connection:
            connection.execute(sa.insert(metadata.tables["regions"]).values(
                country_code="XX", region_code=str(interfere.calls)))  # fmt: skip
            connection.execute(sa.insert(metadata.tables["tenants"]).values(name="other"))
        interfere.calls += 1

    interfere.calls = 0
    with SchemaViz(url, CONFIG) as viz:
        generated = viz.generate().to_dict()
        viz.apply(confirm=database_name(viz), progress=interfere)
        assert viz.verify().ok
    # Compare the relationships by value, because the stored ids differ from the logical ones.
    emails = {u["id"]: u["email"] for u in generated["users"]}
    expected = sorted((emails[o["user_id"]], o["total_amount"]) for o in generated["orders"])
    with engine.connect() as connection:
        joined = orders.join(users, orders.c.user_id == users.c.id)
        rows = connection.execute(
            sa.select(users.c.email, orders.c.total_amount).select_from(joined)
        )
        assert sorted(tuple(r) for r in rows) == expected


@pytest.mark.parametrize("batch", [1, 7, None])
def test_hierarchies_and_cycles_point_at_the_intended_rows(ready, batch, monkeypatch) -> None:
    """Links are written in bulk, so check each one by value and not only for validity."""
    url, engine, metadata = ready
    if batch:
        monkeypatch.setattr("schemaviz.adapters.base.Adapter.link_batch", batch)
    users = metadata.tables["users"]
    config = {**CONFIG, "tables": {"tenants": {"count": 6}, "users": {"count": 1200}}}
    with SchemaViz(url, config) as viz:
        generated = viz.generate().to_dict()["users"]
        viz.apply(confirm=database_name(viz))
    emails = {u["id"]: u["email"] for u in generated}
    expected = {u["email"]: emails.get(u["manager_id"]) for u in generated}
    boss = users.alias()
    query = sa.select(users.c.email, boss.c.email).select_from(
        users.outerjoin(boss, users.c.manager_id == boss.c.id)
    )
    with engine.connect() as connection:
        assert {row[0]: row[1] for row in connection.execute(query)} == expected


def test_verify_finds_real_violations(ready) -> None:
    url, engine, _ = ready
    if engine.dialect.name != "sqlite":
        pytest.skip("only SQLite accepts broken rows without changing the schema")
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
        connection.exec_driver_sql(
            "INSERT INTO users VALUES (1, 99, 'a@example.com', 'A', 'bad', 5, 1, NULL, '2024-01-01 00:00:00')"
        )
    with SchemaViz(url) as viz:
        failed = {r.rule for r in viz.verify().failures}
    assert failed == {"reference (tenant_id) -> tenants", "check ck_status", "check ck_age"}


def test_inspection_connection_cannot_write(ready) -> None:
    url, engine, _ = ready
    if engine.dialect.name == "mssql":
        pytest.skip("SQL Server has no read-only sessions; documented limitation")
    with (
        SchemaViz(url) as viz,
        pytest.raises(Exception, match=r"(?i)read.?only"),
        viz.adapter.reading() as c,
    ):
        c.exec_driver_sql("INSERT INTO tenants (name) VALUES ('x')")


def test_apply_needs_the_database_name(ready) -> None:
    url, engine, metadata = ready
    with SchemaViz(url, CONFIG) as viz, pytest.raises(SafetyError):
        viz.apply(confirm="something else")
    assert total(engine, metadata) == 0
