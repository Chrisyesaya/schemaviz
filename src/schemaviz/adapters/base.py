"""Shared adapter behavior, built on SQLAlchemy reflection."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, quote_plus

import sqlalchemy as sa
from sqlalchemy import types as T
from sqlalchemy.engine import URL, Connection, Engine, Inspector
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from ..core.model import Check, Column, DatabaseSchema, ForeignKey, Kind, Table, UniqueKey
from ..errors import ConnectionFailedError, SchemaVizError


@dataclass(frozen=True)
class Target:
    """Where a connection leads, without credentials."""

    dialect: str
    host: str | None
    port: int | None
    database: str
    schema: str | None
    user: str | None

    def describe(self) -> str:
        where = self.host or "local file"
        if self.port:
            where += f":{self.port}"
        return f"{self.dialect} · {where} · {self.database}" + (
            f" · schema {self.schema}" if self.schema else ""
        )


def scrub(text: str, url: URL) -> str:
    """Remove credentials from a driver message."""
    secrets = [str(url.password)] if url.password else []
    secrets += [
        str(value)
        for key, value in url.query.items()
        if any(word in key.lower() for word in ("pass", "pwd", "secret", "token", "key"))
    ]
    for secret in secrets:
        if secret:
            for form in (secret, quote(secret, safe=""), quote_plus(secret)):
                text = text.replace(form, "***")
    return re.sub(r"://([^:/@\s]+):[^@\s]+@", r"://\1:***@", text)


class Adapter:
    """Reflection, reading and writing for one database."""

    dialect = ""
    #: SQLAlchemy driver used when the URL names only the database.
    default_driver: str | None = None
    #: Python module and extra that provide the driver.
    driver_help: str = ""
    supports_deferral = False
    #: Every reference can be checked at commit, even when it is not declared DEFERRABLE.
    always_deferrable = False
    #: Rows combined in one UPDATE. 100 was the fastest or close to it on every server.
    link_batch = 100
    #: Database defaults that inspection cannot see, stated instead of assumed away.
    limitations: tuple[str, ...] = ()

    def __init__(self, url: URL, schema: str | None = None) -> None:
        if self.default_driver and "+" not in url.drivername:
            url = url.set(drivername=f"{url.drivername}+{self.default_driver}")
        self.url = url
        self.requested_schema = schema
        self._read_engine: Engine | None = None
        self._write_engine: Engine | None = None
        #: Reflected types that a logical kind cannot describe, such as a native enum.
        self._native_types: dict[tuple[str, str], Any] = {}

    # -- connections ---------------------------------------------------------
    @property
    def target(self) -> Target:
        return Target(
            dialect=self.dialect,
            host=self.url.host or "localhost",
            port=self.url.port,
            database=self.url.database or "",
            schema=self.requested_schema,
            user=self.url.username,
        )

    def _create_engine(self, *, read_only: bool) -> Engine:
        return sa.create_engine(self.url, poolclass=sa.pool.NullPool, hide_parameters=True)

    def _begin_read_only(self, connection: Connection) -> None:
        """Ask the database itself to reject writes, where it can."""

    def _begin_write(self, connection: Connection) -> None:
        """Prepare a write transaction."""

    @contextmanager
    def reading(self) -> Iterator[Connection]:
        """A connection for inspection. Always rolled back."""
        with self._explained():
            if self._read_engine is None:
                self._read_engine = self._create_engine(read_only=True)
            with self._read_engine.connect() as connection:
                self._begin_read_only(connection)
                try:
                    yield connection
                finally:
                    connection.rollback()

    @contextmanager
    def writing(self) -> Iterator[Connection]:
        """One transaction: committed when the block succeeds, rolled back otherwise."""
        if self._write_engine is None:
            with self._explained():
                self._write_engine = self._create_engine(read_only=False)
        with self._write_engine.connect() as connection, connection.begin():
            self._begin_write(connection)
            yield connection

    @contextmanager
    def _explained(self) -> Iterator[None]:
        try:
            yield
        except SchemaVizError:
            raise
        except ModuleNotFoundError as exc:
            raise ConnectionFailedError(
                f"The {self.dialect} driver is not installed ({exc.name}).",
                suggestion=self.driver_help,
            ) from None
        except sa.exc.NoSuchTableError as exc:
            raise ConnectionFailedError(f"Table not found: {exc}") from None
        except (DBAPIError, sqlite3.Error) as exc:
            original = getattr(exc, "orig", None) or exc
            raise ConnectionFailedError(
                f"Could not read {self.target.describe()}: {self.scrub(str(original)).strip()}",
                suggestion="Check that the server is running and that the URL is correct. "
                "Special characters in a password must be percent-encoded.",
            ) from None
        except SQLAlchemyError as exc:
            raise ConnectionFailedError(self.scrub(str(exc))) from None

    def scrub(self, text: str) -> str:
        return scrub(text, self.url)

    def server_version(self) -> str:
        with self.reading() as connection:
            info = connection.dialect.server_version_info
            return ".".join(str(part) for part in info or ())

    def close(self) -> None:
        for engine in (self._read_engine, self._write_engine):
            if engine is not None:
                engine.dispose()

    def schema_names(self) -> list[str]:
        """Schemas that the user can choose from."""
        with self.reading() as connection:
            names = sa.inspect(connection).get_schema_names()
        hidden = {"information_schema", "mysql", "performance_schema", "sys", "guest"}
        return sorted(n for n in names if n not in hidden and not n.startswith(("pg_", "db_")))

    # -- inspection ----------------------------------------------------------
    def inspect(self) -> DatabaseSchema:
        """Read schema metadata. Never reads rows."""
        with self.reading() as connection:
            inspector = sa.inspect(connection)
            names = sorted(inspector.get_table_names(schema=self.requested_schema))
            tables = {name: self._table(connection, inspector, name) for name in names}
            return DatabaseSchema(
                self.dialect,
                tables,
                name=self.requested_schema or inspector.default_schema_name,
                notes=tuple(self.limitations),
            )

    def _table(self, connection: Connection, inspector: Inspector, name: str) -> Table:
        schema = self.requested_schema
        notes: list[str] = []
        primary = tuple(inspector.get_pk_constraint(name, schema=schema)["constrained_columns"])
        raw_columns = inspector.get_columns(name, schema=schema)
        checks = self._checks(connection, inspector, name, notes)
        columns = []
        for raw in raw_columns:
            column, extra = self._column(connection, name, dict(raw), primary)
            columns.append(column)
            checks.extend(extra)
        foreign_keys = []
        for item in inspector.get_foreign_keys(name, schema=schema):
            options = item.get("options") or {}
            foreign_keys.append(
                ForeignKey(
                    columns=tuple(item["constrained_columns"]),
                    ref_table=item["referred_table"],
                    ref_columns=tuple(item["referred_columns"])
                    or self._implicit_target(inspector, item),
                    name=item.get("name"),
                    ref_schema=self._foreign_schema(inspector, item.get("referred_schema")),
                    deferrable=self.always_deferrable
                    or (self.supports_deferral and bool(options.get("deferrable"))),
                )
            )
        foreign_keys = self._local_references(foreign_keys, notes)
        unique = self._unique_keys(inspector, name, notes)
        notes.extend(self._extra_notes(connection, name))
        return Table(
            name=name,
            columns=tuple(columns),
            primary_key=primary,
            foreign_keys=tuple(foreign_keys),
            unique_keys=tuple(unique),
            checks=tuple(checks),
            notes=tuple(notes),
        )

    def _implicit_target(self, inspector: Inspector, item: Any) -> tuple[str, ...]:
        """``REFERENCES parent`` without columns means the parent's primary key."""
        constraint = inspector.get_pk_constraint(
            item["referred_table"], schema=item.get("referred_schema") or self.requested_schema
        )
        return tuple(constraint["constrained_columns"])

    def _foreign_schema(self, inspector: Inspector, schema: str | None) -> str | None:
        own = self.requested_schema or inspector.default_schema_name
        return None if schema in {None, own} else schema

    def _local_references(self, keys: list[ForeignKey], notes: list[str]) -> list[ForeignKey]:
        """Mark references into other schemas so they can never match a local table."""
        result = []
        for key in keys:
            if key.ref_schema:
                notes.append(
                    f"({', '.join(key.columns)}) references {key.ref_schema}.{key.ref_table}; "
                    "references to other schemas are not generated."
                )
                key = ForeignKey(
                    key.columns,
                    f"{key.ref_schema}.{key.ref_table}",
                    key.ref_columns,
                    key.name,
                    key.ref_schema,
                )
            result.append(key)
        return result

    def _unique_keys(self, inspector: Inspector, name: str, notes: list[str]) -> list[UniqueKey]:
        schema = self.requested_schema
        found: dict[frozenset[str], UniqueKey] = {}
        for item in self._unique_constraints(inspector, name):
            columns = tuple(item["column_names"])
            found.setdefault(frozenset(columns), UniqueKey(columns, item.get("name")))
        for index in inspector.get_indexes(name, schema=schema):
            if not index.get("unique"):
                continue
            names = index["column_names"]
            if any(c is None for c in names):
                notes.append(
                    f"unique index {index.get('name')} uses an expression and is not enforced "
                    "during generation; the database will reject duplicates."
                )
                continue
            options = index.get("dialect_options") or {}
            if any(key.endswith("_where") for key in options):
                notes.append(
                    f"partial unique index {index.get('name')} is treated as unique for all rows."
                )
            columns = tuple(str(c) for c in names)
            found.setdefault(frozenset(columns), UniqueKey(columns, index.get("name")))
        return list(found.values())

    def _unique_constraints(self, inspector: Inspector, name: str) -> list[Any]:
        return list(inspector.get_unique_constraints(name, schema=self.requested_schema))

    def _checks(
        self, connection: Connection, inspector: Inspector, name: str, notes: list[str]
    ) -> list[Check]:
        items = inspector.get_check_constraints(name, schema=self.requested_schema)
        return [Check(item["sqltext"], item.get("name")) for item in items]

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        return []

    def _is_auto(self, raw: dict[str, Any], primary: tuple[str, ...]) -> bool:
        return bool(raw.get("identity")) or raw.get("autoincrement") is True

    def _column(
        self, connection: Connection, table: str, raw: dict[str, Any], primary: tuple[str, ...]
    ) -> tuple[Column, list[Check]]:
        checks: list[Check] = []
        type_ = raw["type"]
        type_name = self._type_name(connection, type_)
        nullable = bool(raw.get("nullable", True)) and raw["name"] not in primary
        if type(type_).__name__ == "DOMAIN":
            for item in getattr(type_, "constraints", None) or []:
                text = re.sub(r"\bVALUE\b", f'"{raw["name"]}"', item["check"])
                checks.append(Check(text, item.get("name")))
            nullable = nullable and not getattr(type_, "not_null", False)
            type_ = type_.data_type
        if type(type_).__name__ in {"MONEY", "SMALLMONEY"}:
            type_ = T.Numeric(10 if type(type_).__name__ == "SMALLMONEY" else 17, 2)
        auto = self._is_auto(raw, primary)
        facts = classify(type_, type_name)
        if facts["kind"] in {Kind.ENUM, Kind.JSON, Kind.UNKNOWN}:
            self._native_types[table, raw["name"]] = type_
        column = Column(
            name=raw["name"],
            type_name=type_name,
            nullable=nullable,
            has_default=raw.get("default") is not None and not auto,
            auto=auto,
            generated=bool(raw.get("computed")),
            **facts,
        )
        return column, checks

    def _type_name(self, connection: Connection, type_: Any) -> str:
        try:
            return str(type_.compile(dialect=connection.dialect))
        except SQLAlchemyError:
            return type(type_).__name__

    # -- reading and writing -------------------------------------------------
    def sql_table(self, table: Table) -> sa.Table:
        """A lightweight SQLAlchemy table. Identifiers are quoted by the dialect."""
        return sa.Table(
            table.name,
            sa.MetaData(),
            *(
                sa.Column(
                    sa.sql.quoted_name(c.name, quote=True),
                    self._native_types.get((table.name, c.name)) or sql_type(c),
                    primary_key=c.name in table.primary_key,
                    autoincrement=c.auto,
                )
                for c in table.columns
            ),
            schema=self.requested_schema,
        )

    def read_keys(self, table: Table, columns: Sequence[str]) -> list[dict[str, Any]]:
        """Key columns of existing rows. Only called for tables with ``use_existing``."""
        source = self.sql_table(table)
        order = [source.c[c] for c in (table.primary_key or tuple(columns))]
        query = sa.select(*(source.c[c] for c in columns)).order_by(*order)
        with self.reading() as connection:
            return [dict(row._mapping) for row in connection.execute(query)]

    def highest_key(self, table: Table, column: str) -> int:
        source = self.sql_table(table)
        with self.reading() as connection:
            return int(connection.scalar(sa.select(sa.func.max(source.c[column]))) or 0)

    def count_rows(self, connection: Connection, table: Table) -> int:
        source = self.sql_table(table)
        return int(connection.scalar(sa.select(sa.func.count()).select_from(source)) or 0)

    def insert_returning(
        self, connection: Connection, source: sa.Table, rows: list[dict[str, Any]], key: str
    ) -> list[Any]:
        """Insert rows and return the generated key of each one, in order."""
        statement = sa.insert(source).returning(source.c[key], sort_by_parameter_order=True)
        return list(connection.execute(statement, rows).scalars())

    def refuse_unsafe_tables(self, tables: Sequence[Table]) -> None:
        """Raise when a table could not be rolled back."""


def classify(type_: Any, type_name: str) -> dict[str, Any]:
    """Map a reflected SQLAlchemy type to a logical kind and its limits."""
    if isinstance(type_, T.Enum):
        return {"kind": Kind.ENUM, "enum_values": tuple(type_.enums)}
    if isinstance(type_, T.Uuid):
        return {"kind": Kind.UUID}
    if isinstance(type_, T.Boolean):
        return {"kind": Kind.BOOLEAN}
    if isinstance(type_, T.Integer):
        upper = type_name.upper()
        bits = 32
        for marker, size in (("BIG", 64), ("SMALL", 16), ("TINY", 8), ("MEDIUM", 24)):
            if marker in upper:
                bits = size
        if "UNSIGNED" in upper:
            return {"kind": Kind.INTEGER, "min_int": 0, "max_int": 2**bits - 1}
        return {"kind": Kind.INTEGER, "min_int": -(2 ** (bits - 1)), "max_int": 2 ** (bits - 1) - 1}
    if isinstance(type_, T.Float):
        return {"kind": Kind.FLOAT}
    if isinstance(type_, T.Numeric):
        return {"kind": Kind.DECIMAL, "precision": type_.precision, "scale": type_.scale}
    if isinstance(type_, T.DateTime):
        return {"kind": Kind.DATETIME, "timezone": bool(type_.timezone)}
    if isinstance(type_, T.Date):
        return {"kind": Kind.DATE}
    if isinstance(type_, T.Time):
        return {"kind": Kind.TIME}
    if isinstance(type_, T.JSON):
        return {"kind": Kind.JSON}
    if isinstance(type_, T._Binary):
        return {"kind": Kind.BINARY, "length": getattr(type_, "length", None)}
    if isinstance(type_, T.String):
        return {"kind": Kind.STRING, "length": type_.length}
    return {"kind": Kind.UNKNOWN}


def sql_type(column: Column) -> Any:
    """The type used to bind values. Unknown types are passed to the driver as they are."""
    simple: dict[Kind, Any] = {
        Kind.INTEGER: T.BigInteger() if (column.max_int or 0) > 2**31 else T.Integer(),
        Kind.DECIMAL: T.Numeric(column.precision, column.scale),
        Kind.FLOAT: T.Float(),
        Kind.STRING: T.String(column.length),
        Kind.BOOLEAN: T.Boolean(),
        Kind.DATE: T.Date(),
        Kind.TIME: T.Time(),
        Kind.DATETIME: T.DateTime(timezone=column.timezone),
        Kind.UUID: T.Uuid(),
        Kind.JSON: T.JSON(),
        Kind.BINARY: T.LargeBinary(),
    }
    return simple.get(column.kind, T.NullType())
