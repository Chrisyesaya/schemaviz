"""Schema model. Nothing in here knows about a database driver."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Kind(str, Enum):
    """Logical column type, independent of the database dialect."""

    INTEGER = "integer"
    DECIMAL = "decimal"
    FLOAT = "float"
    STRING = "string"
    BOOLEAN = "boolean"
    DATE = "date"
    TIME = "time"
    DATETIME = "datetime"
    UUID = "uuid"
    JSON = "json"
    ENUM = "enum"
    BINARY = "binary"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Column:
    name: str
    kind: Kind
    type_name: str = ""
    nullable: bool = True
    length: int | None = None
    precision: int | None = None
    scale: int | None = None
    min_int: int | None = None
    max_int: int | None = None
    timezone: bool = False
    enum_values: tuple[str, ...] = ()
    has_default: bool = False
    #: The database assigns the value on insert (identity, serial, AUTO_INCREMENT).
    auto: bool = False
    #: The value is computed by the database and can never be written.
    generated: bool = False


@dataclass(frozen=True)
class ForeignKey:
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    name: str | None = None
    ref_schema: str | None = None
    deferrable: bool = False


@dataclass(frozen=True)
class UniqueKey:
    columns: tuple[str, ...]
    name: str | None = None
    primary: bool = False


@dataclass(frozen=True)
class Check:
    sql: str
    name: str | None = None


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[ForeignKey, ...] = ()
    unique_keys: tuple[UniqueKey, ...] = ()
    checks: tuple[Check, ...] = ()
    #: Limitations found while inspecting, in plain words.
    notes: tuple[str, ...] = ()

    def column(self, name: str) -> Column:
        for col in self.columns:
            if col.name == name:
                return col
        raise KeyError(f"{self.name}.{name}")

    def has_column(self, name: str) -> bool:
        return any(col.name == name for col in self.columns)

    @property
    def all_unique_keys(self) -> tuple[UniqueKey, ...]:
        """Primary key first, then unique constraints and indexes, without repeats."""
        keys: list[UniqueKey] = []
        if self.primary_key:
            keys.append(UniqueKey(self.primary_key, "primary key", primary=True))
        seen = {frozenset(k.columns) for k in keys}
        for key in self.unique_keys:
            if frozenset(key.columns) not in seen:
                seen.add(frozenset(key.columns))
                keys.append(key)
        return tuple(keys)


@dataclass(frozen=True)
class DatabaseSchema:
    dialect: str
    tables: dict[str, Table] = field(default_factory=dict)
    name: str | None = None
    notes: tuple[str, ...] = ()

    def table(self, name: str) -> Table:
        return self.tables[name]
