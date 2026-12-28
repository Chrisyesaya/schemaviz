from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from schemaviz import Registry, registry
from schemaviz.config import parse_config
from schemaviz.core.checks import Hints
from schemaviz.core.engine import Engine, make_unique
from schemaviz.core.generators import ColumnContext, RowContext, coerce
from schemaviz.core.graph import order_tables, to_mermaid
from schemaviz.core.infer import infer, snake
from schemaviz.core.model import Check, Column, DatabaseSchema, ForeignKey, Kind, Table, UniqueKey
from schemaviz.core.planner import build_plan
from schemaviz.core.pools import Pools
from schemaviz.core.rng import stream
from schemaviz.core.validate import DatasetValidator
from schemaviz.errors import ConfigError, GenerationError, PlanError


def key(name: str = "id", *, auto: bool = True, kind: Kind = Kind.INTEGER) -> Column:
    return Column(name, kind, nullable=False, auto=auto, max_int=2**31 - 1, min_int=-(2**31))


def ref(name: str, *, nullable: bool = False) -> Column:
    return Column(name, Kind.INTEGER, nullable=nullable)


def text(name: str, length: int | None = 100, *, nullable: bool = False) -> Column:
    return Column(name, Kind.STRING, "VARCHAR", nullable=nullable, length=length)


def fk(column: str, table: str, target: str = "id", **extra) -> ForeignKey:
    return ForeignKey((column,), table, (target,), **extra)


def schema(*tables: Table) -> DatabaseSchema:
    return DatabaseSchema("sqlite", {t.name: t for t in tables})


def run(db: DatabaseSchema, **config) -> dict[str, list[dict]]:
    """Generate, validate independently, and return all rows."""
    plan = build_plan(db, parse_config(config))
    counts = {n: t.count for n, t in plan.tables.items()}
    validator = DatasetValidator(db, counts)
    rows: dict[str, list[dict]] = {n: [] for n in plan.order}
    for batch in Engine(plan).batches():
        validator.consume(batch)
        rows[batch.table].extend(batch.rows)
    report = validator.finish()
    assert report.ok, report.failures
    return rows


# -- ordering ----------------------------------------------------------------


def test_parents_come_first() -> None:
    db = schema(
        Table("c", (key(), ref("b_id")), ("id",), (fk("b_id", "b"),)),
        Table("b", (key(), ref("a_id")), ("id",), (fk("a_id", "a"),)),
        Table("a", (key(),), ("id",)),
    )
    assert order_tables(db, db.tables).order == ("a", "b", "c")


def test_cycle_is_cut_at_the_nullable_reference() -> None:
    db = schema(
        Table("dept", (key(), ref("head_id", nullable=True)), ("id",), (fk("head_id", "emp"),)),
        Table("emp", (key(), ref("dept_id")), ("id",), (fk("dept_id", "dept"),)),
    )
    ordering = order_tables(db, db.tables)
    assert ordering.order == ("dept", "emp")
    assert [(t, f.columns) for t, f in ordering.deferred] == [("dept", ("head_id",))]
    assert ordering.cycles == (("dept", "emp"),)
    rows = run(db, generation={"null_probability": 0})
    assert {r["head_id"] for r in rows["dept"]} <= {r["id"] for r in rows["emp"]}


def test_mandatory_cycle_is_refused_with_advice() -> None:
    db = schema(
        Table("a", (key(), ref("b_id")), ("id",), (fk("b_id", "b"),)),
        Table("b", (key(), ref("a_id")), ("id",), (fk("a_id", "a"),)),
    )
    plan = build_plan(db, parse_config({}))
    with pytest.raises(PlanError, match="mandatory circular") as caught:
        plan.raise_for_errors()
    assert "nullable" in (caught.value.suggestion or "")


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_random_schemas_are_generated_consistently(data) -> None:
    """Any graph whose references are nullable or point backwards must work."""
    size = data.draw(st.integers(1, 6))
    tables = []
    for i in range(size):
        columns, keys = [key()], []
        for j in range(size):
            if data.draw(st.booleans()):
                nullable = j >= i or data.draw(st.booleans())
                columns.append(ref(f"t{j}_id", nullable=nullable))
                keys.append(fk(f"t{j}_id", f"t{j}"))
        tables.append(Table(f"t{i}", tuple(columns), ("id",), tuple(keys)))
    run(schema(*tables), generation={"seed": data.draw(st.integers(0, 99)), "default_count": 15})


# -- constraints -------------------------------------------------------------


def junction(count: int, **config) -> dict[str, list[dict]]:
    db = schema(
        Table("a", (key(),), ("id",)),
        Table("b", (key(),), ("id",)),
        Table(
            "ab", (ref("a_id"), ref("b_id")), ("a_id", "b_id"), (fk("a_id", "a"), fk("b_id", "b"))
        ),
    )
    tables = {"a": {"count": 9}, "b": {"count": 7}, "ab": {"count": count}}
    return run(db, tables=tables, **config)


@given(st.integers(1, 63), st.integers(0, 10**6))
@settings(deadline=None)
def test_unique_pairs_up_to_the_last_combination(count: int, seed: int) -> None:
    rows = junction(count, generation={"seed": seed})["ab"]
    assert len({(r["a_id"], r["b_id"]) for r in rows}) == count


def test_impossible_unique_count_is_an_error() -> None:
    with pytest.raises(PlanError, match="at most 63 rows"):
        junction(64)


def test_shared_columns_of_composite_references_agree() -> None:
    """Multi-tenant pattern: both references must stay inside the same tenant."""
    tenant = fk("tenant_id", "tenants")
    db = schema(
        Table("tenants", (key(),), ("id",)),
        *(
            Table(name, (ref("tenant_id"), key("id", auto=False)), ("tenant_id", "id"), (tenant,))
            for name in ("users", "projects")
        ),
        Table(
            "tasks",
            (key(), ref("tenant_id"), ref("user_id"), ref("project_id")),
            ("id",),
            (
                tenant,
                ForeignKey(("tenant_id", "user_id"), "users", ("tenant_id", "id")),
                ForeignKey(("tenant_id", "project_id"), "projects", ("tenant_id", "id")),
            ),
        ),
    )
    assert len(run(db, tables={"tenants": {"count": 8}})["tasks"]) == 100


def test_unique_text_is_kept_within_its_length() -> None:
    db = schema(Table("t", (key(), text("email", 24)), ("id",), (), (UniqueKey(("email",)),)))
    rows = run(db, tables={"t": {"count": 5000}})["t"]
    assert len({r["email"] for r in rows}) == 5000
    assert all(len(r["email"]) <= 24 for r in rows)


def test_unique_choice_uses_every_value_once() -> None:
    db = schema(
        Table("t", (key(), text("status")), ("id",), (), (UniqueKey(("status",)),),
              (Check("status IN ('a','b','c')"),))
    )  # fmt: skip
    assert Counter(r["status"] for r in run(db, tables={"t": {"count": 3}})["t"]) == {
        "a": 1,
        "b": 1,
        "c": 1,
    }
    with pytest.raises(GenerationError, match="only 3 different values"):
        run(db, tables={"t": {"count": 4}})


def orders_per_user(distribution: str) -> list[int]:
    rule = {"generator": "reference", "distribution": distribution}
    rows = run(
        people(),
        tables={"users": {"count": 50}, "orders": {"count": 1000, "columns": {"user_id": rule}}},
    )
    counts = Counter(r["user_id"] for r in rows["orders"])
    return sorted((counts[i + 1] for i in range(50)), reverse=True)


def test_reference_distributions() -> None:
    assert orders_per_user("even") == [20] * 50
    skewed, uniform = orders_per_user("skewed"), orders_per_user("uniform")
    assert sum(skewed[:5]) > 350 > 200 > sum(uniform[:5])
    with pytest.raises(ConfigError, match="accepts only 'distribution'"):
        orders_per_user("zipf")


def test_mandatory_self_reference_starts_with_itself() -> None:
    db = schema(Table("t", (key(auto=False), ref("parent_id")), ("id",), (fk("parent_id", "t"),)))
    rows = run(db)["t"]
    assert rows[0]["parent_id"] == rows[0]["id"]


def test_derived_column_follows_its_equation() -> None:
    price = Column("price", Kind.DECIMAL, nullable=False, precision=10, scale=2)
    total = Column("total", Kind.DECIMAL, nullable=False, precision=12, scale=2)
    db = schema(
        Table(
            "t",
            (key(), ref("quantity"), price, total),
            ("id",),
            checks=(Check("total = quantity * price"),),
        )
    )
    assert all(r["total"] == r["quantity"] * r["price"] for r in run(db)["t"])


def test_unsatisfiable_rule_names_the_constraint() -> None:
    db = schema(Table("t", (key(), ref("age")), ("id",), checks=(Check("age >= 18", "adult"),)))
    with pytest.raises(GenerationError, match="adult"):
        run(db, tables={"t": {"columns": {"age": {"generator": "integer", "min": 1, "max": 5}}}})


def test_uninterpreted_check_is_reported() -> None:
    db = schema(Table("t", (key(), text("code")), ("id",), checks=(Check("code ~ '^x'", "shape"),)))
    plan = build_plan(db, parse_config({}))
    assert any(i.severity == "warning" and "shape" in i.message for i in plan.issues)


def test_unsupported_mandatory_type_stops_the_plan() -> None:
    db = schema(
        Table("t", (key(), Column("geo", Kind.UNKNOWN, "GEOMETRY", nullable=False)), ("id",))
    )
    with pytest.raises(PlanError, match="GEOMETRY"):
        build_plan(db, parse_config({})).raise_for_errors()


# -- reproducibility ---------------------------------------------------------


def people(*extra: Column) -> DatabaseSchema:
    created = Column("created_at", Kind.DATETIME, nullable=False)
    return schema(
        Table("users", (key(), text("first_name"), text("email"), created, *extra), ("id",)),
        Table("orders", (key(), ref("user_id"), created), ("id",), (fk("user_id", "users"),)),
    )


def test_same_seed_same_data_whatever_the_batch_size() -> None:
    first = run(people(), generation={"seed": 5, "batch_size": 7})
    assert first == run(people(), generation={"seed": 5, "batch_size": 1000})
    assert first != run(people(), generation={"seed": 6})


def test_new_column_leaves_other_columns_alone() -> None:
    before = run(people())
    after = run(people(Column("score", Kind.INTEGER, nullable=False)))
    assert before["orders"] == after["orders"]
    assert [r["email"] for r in before["users"]] == [r["email"] for r in after["users"]]


def test_rows_are_coherent() -> None:
    rows = run(people())
    created = {r["id"]: r["created_at"] for r in rows["users"]}
    assert all(r["created_at"] >= created[r["user_id"]] for r in rows["orders"])
    for row in rows["users"]:
        assert row["email"].startswith(row["first_name"].lower())
        assert row["email"].rpartition("@")[2] in {"example.com", "example.org", "example.net"}


# -- generators --------------------------------------------------------------


def context(column: Column, **extra) -> ColumnContext:
    pools = Pools(1, extra.pop("locale", "en_US"))
    return ColumnContext("t", column, stream(1, "t"), pools, 1, 10, datetime(2024, 1, 1),
                         datetime(2025, 1, 1), **extra)  # fmt: skip


@pytest.mark.parametrize("name", [n for n in registry.names() if n not in {"null"}])
def test_every_builtin_generator_produces_a_value(name: str) -> None:
    params = {
        "constant": {"value": 1}, "choice": {"values": [1]}, "pattern": {"pattern": "A-##"},
        "from_parent": {"column": "x"}, "faker": {"method": "word"},
    }.get(name, {})  # fmt: skip
    column = text("x")
    if name == "array":
        column = Column("x", Kind.ARRAY, item=Column("", Kind.INTEGER))
    ctx = context(column)
    values = registry.build(name, ctx, params)
    row = RowContext(0, ctx.rng, ctx.pools, ctx.start)
    if name == "from_parent":
        row.parents[("x_id",)] = {"x": 5}
    assert values.fn(row) is not None
    if values.size:
        assert values.at is not None
        assert values.at(0) is not None
        assert values.at(values.size - 1) is not None
    assert registry.spec(name).doc


@given(st.integers(-1000, 1000), st.integers(0, 500), st.booleans(), st.booleans())
def test_numbers_respect_check_bounds(
    low: int, width: int, open_low: bool, open_high: bool
) -> None:
    width += 2
    hints = Hints(
        minimum=low, min_inclusive=not open_low, maximum=low + width, max_inclusive=not open_high
    )
    for kind, name in (
        (Kind.INTEGER, "integer"),
        (Kind.DECIMAL, "decimal"),
        (Kind.DECIMAL, "money"),
    ):
        ctx = context(Column("n", kind, scale=2, precision=10), hints=hints)
        values = registry.build(name, ctx, {})
        for _ in range(5):
            value = values.fn(RowContext(0, ctx.rng, ctx.pools, ctx.start))
            assert low < value if open_low else low <= value
            assert value < low + width if open_high else value <= low + width


def test_parameter_mistakes_are_explained() -> None:
    ctx = context(text("x"))
    with pytest.raises(ConfigError, match="does not accept maximum"):
        registry.build("integer", ctx, {"maximum": 3})
    with pytest.raises(ConfigError, match="needs values"):
        registry.build("choice", ctx, {})
    with pytest.raises(ConfigError) as caught:
        registry.build("emial", ctx, {})
    assert "'email'" in (caught.value.suggestion or "")


def test_custom_generator_in_an_isolated_registry() -> None:
    mine = registry.copy()

    @mine.register("vat_id")
    def vat_id(ctx: ColumnContext, *, country: str = "XX"):
        """A made-up VAT number."""
        return lambda row: f"{country}{row.index:08d}"

    db = schema(Table("t", (key(), text("vat")), ("id",)))
    config = parse_config(
        {"tables": {"t": {"columns": {"vat": {"generator": "vat_id", "country": "ID"}}}}}
    )
    batch = next(Engine(build_plan(db, config, mine)).batches())
    assert batch.rows[3]["vat"] == "ID00000003"
    assert "vat_id" not in registry.names()
    assert isinstance(mine, Registry)


@pytest.mark.parametrize(
    ("value", "column", "expected"),
    [
        ("abcdef", text("x", 3), "abc"),
        (Decimal("1.005"), Column("x", Kind.DECIMAL, scale=2), Decimal("1.00")),
        (datetime(2024, 1, 2, 3), Column("x", Kind.DATE), datetime(2024, 1, 2).date()),
        (
            "2024-01-02",
            Column("x", Kind.DATETIME, timezone=True),
            datetime(2024, 1, 2, tzinfo=timezone.utc),
        ),
        (True, Column("x", Kind.INTEGER), 1),
        (5, text("x"), "5"),
    ],
)
def test_coerce(value, column: Column, expected) -> None:
    assert coerce(value, column) == expected


@pytest.mark.parametrize(
    ("column", "table", "expected"),
    [
        ("customerEmail", "t", "email"),
        ("name", "customers", "full_name"),
        ("name", "products", "product_name"),
        ("name", "categories", "category"),
        ("ZipCode", "t", "postal_code"),
        ("username", "t", "username"),
        ("billing_city", "t", "city"),
        ("notes", "t", "description"),
        ("name", "module_records", "label"),
        ("middle_name", "t", "first_name"),
        ("timezone", "t", "faker"),
    ],
)
def test_inference_by_name(column: str, table: str, expected: str) -> None:
    col = text(column)
    assert infer(Table(table, (col,)), col, Hints(), unique=False, count=10).generator == expected


@given(st.text(alphabet="abc@ .", max_size=40), st.integers(8, 40))
def test_make_unique_respects_the_limit(value: str, limit: int) -> None:
    domain = value.partition("@")[2]
    if "@" in value and len(domain) + 5 > limit:
        return
    result = make_unique(value[:limit], "123", limit)
    assert "123" in result
    assert len(result) <= limit


def test_snake() -> None:
    assert [snake(n) for n in ("customerId", "HTTPServer", "order-Date")] == [
        "customer_id", "http_server", "order_date",
    ]  # fmt: skip


def test_mermaid_escapes_odd_names() -> None:
    db = schema(Table('we"ird {x}', (key(),), ("id",)))
    assert "we_ird__x_" in to_mermaid(db)


def test_colombian_places_are_used_for_es_co_locale() -> None:
    db = schema(
        Table(
            "users",
            (key(), text("city"), text("state"), text("postal_code"), text("country")),
            ("id",),
        )
    )
    config = parse_config({"generation": {"locale": "es_CO", "seed": 1}})
    plan = build_plan(db, config)
    rows = next(Engine(plan).batches()).rows[:20]
    cities = {row["city"] for row in rows}
    assert cities <= {"Bogotá", "Medellín", "Cali", "Barranquilla"}
    assert len(cities) >= 3
    assert all(row["country"] == "Colombia" for row in rows)
