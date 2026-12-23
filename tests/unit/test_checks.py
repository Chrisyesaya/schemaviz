from datetime import date, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from schemaviz.core.checks import HintSet, UnsupportedCheck, evaluate, parse_check

COLUMNS = ["age", "status", "price", "start_date", "end_date", "code", "qty", "total"]


def holds(sql: str, **row) -> object:
    return evaluate(parse_check(sql, COLUMNS), row)


@pytest.mark.parametrize(
    ("sql", "row", "expected"),
    [
        ("age >= 18", {"age": 18}, True),
        ("age >= 18", {"age": 17}, False),
        ("age >= 18", {"age": None}, None),
        ("age BETWEEN 18 AND 99", {"age": 100}, False),
        ("age NOT BETWEEN 18 AND 99", {"age": 100}, True),
        ("status IN ('a', 'b')", {"status": "b"}, True),
        ("status NOT IN ('a', 'b')", {"status": "b"}, False),
        ("end_date IS NULL OR end_date > start_date", {"start_date": 5, "end_date": None}, True),
        ("start_date <= end_date", {"start_date": date(2024, 1, 2), "end_date": date(2024, 1, 1)}, False),
        ("start_date > '2024-01-01'", {"start_date": datetime(2023, 1, 1)}, False),
        ("total = qty * price", {"total": Decimal("6"), "qty": 2, "price": Decimal("3")}, True),
        ("code LIKE 'A_%'", {"code": "AB"}, True),
        ("length(code) = 3", {"code": "ABCD"}, False),
        ("status = 'it''s'", {"status": "it's"}, True),
        ("NOT (age < 0)", {"age": 1}, True),
        ("age % 2 = 0", {"age": 3}, False),
        # PostgreSQL
        ("((price > (0)::numeric))", {"price": Decimal("0.00")}, False),
        ("((status)::text = ANY ((ARRAY['a'::character varying, 'b'::character varying])::text[]))",
         {"status": "c"}, False),
        # MySQL and MariaDB
        ("(`status` in (_utf8mb4'a',_utf8mb4'b'))", {"status": "a"}, True),
        # SQL Server
        ("([age]>=(18) AND [age]<=(99))", {"age": 200}, False),
        ("([status]='b' OR [status]='a')", {"status": "a"}, True),
    ],
)  # fmt: skip
def test_evaluation(sql: str, row: dict, expected: object) -> None:
    assert holds(sql, **row) is expected


@pytest.mark.parametrize(
    "sql",
    [
        "__import__('os').system('echo hi')",
        "code ~ '^[a-z]+$'",
        "regexp_like(code, 'x')",
        "age > (SELECT 1)",
        "unknown_column > 1",
        "age >",
        "",
        "age > 1; DROP TABLE users",
        "(" * 5000 + "age" + ")" * 5000,
    ],
)
def test_unsupported_expressions_are_reported_not_guessed(sql: str) -> None:
    with pytest.raises(UnsupportedCheck):
        parse_check(sql, COLUMNS)


@given(st.text(max_size=60))
def test_parser_never_crashes(sql: str) -> None:
    try:
        node = parse_check(sql, COLUMNS)
    except UnsupportedCheck:
        return
    evaluate(node, {})


def hints(*checks: str):
    found = HintSet()
    for sql in checks:
        found.add(parse_check(sql, COLUMNS))
    return found


def test_hints_from_bounds() -> None:
    age = hints("age >= 18 AND age < 100", "age > 10").get("age")
    assert (age.minimum, age.min_inclusive) == (18, True)
    assert (age.maximum, age.max_inclusive) == (100, False)
    assert hints("0 < price").get("price").min_inclusive is False


def test_hints_from_choices() -> None:
    assert hints("status IN ('a','b')").get("status").choices == ["a", "b"]
    assert hints("[status]='b' OR [status]='a'").get("status").choices == ["b", "a"]
    assert hints("status IS NULL OR status IN ('a','b')").get("status").choices == ["a", "b"]


def test_alternatives_over_different_columns_give_no_hint() -> None:
    assert hints("age > 5 OR price > 5").columns == {}


def test_hints_from_equations_and_lengths() -> None:
    assert hints("total = price * qty").get("total").derived is not None
    assert hints("length(code) = 4").get("code").min_length == 4
