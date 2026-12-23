"""Versioned YAML configuration."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy.engine import make_url

from .errors import ConfigError

DEFAULT_CONFIG_NAME = "schemaviz.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ColumnRule(BaseModel):
    """A rule for one column. Extra keys are passed to the generator as parameters."""

    model_config = ConfigDict(extra="allow")

    generator: str | None = None
    null_probability: float | None = Field(default=None, ge=0, le=1)

    @property
    def params(self) -> dict[str, Any]:
        return dict(self.model_extra or {})

    @model_validator(mode="after")
    def _needs_generator(self) -> ColumnRule:
        if self.generator is None and self.params:
            names = ", ".join(sorted(self.params))
            raise ValueError(f"'{names}' needs a 'generator' next to it")
        return self


class TableRule(_Strict):
    count: int | None = Field(default=None, ge=0)
    #: Reference rows already in the database instead of generating this table.
    use_existing: bool = False
    columns: dict[str, ColumnRule] = Field(default_factory=dict)


class DatabaseSection(_Strict):
    url_env: str = "DATABASE_URL"
    #: Only for URLs without a password, such as SQLite files.
    url: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")

    @field_validator("url")
    @classmethod
    def _no_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            url = make_url(value)
        except Exception:
            raise ValueError("not a valid database URL") from None
        if url.password or any("pass" in k.lower() or "pwd" in k.lower() for k in url.query):
            raise ValueError(
                "passwords are not allowed in configuration files; "
                "put the URL in an environment variable and set 'url_env'"
            )
        return value


class GenerationSection(_Strict):
    seed: int = 0
    locale: str = "en_US"
    batch_size: int = Field(default=1000, ge=1, le=100_000)
    default_count: int = Field(default=100, ge=0)
    null_probability: float = Field(default=0.1, ge=0, le=1)
    #: Fixed window, so that a seed gives the same dates on any day.
    start: datetime = datetime(2024, 1, 1)
    end: datetime = datetime(2026, 1, 1)

    @field_validator("start", "end")
    @classmethod
    def _naive(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=None)

    @model_validator(mode="after")
    def _ordered(self) -> GenerationSection:
        if self.start >= self.end:
            raise ValueError("'start' must be before 'end'")
        return self


class SafetySection(_Strict):
    #: Remote hosts that you confirm are development or test servers.
    allowed_hosts: list[str] = Field(default_factory=list)


class Profile(_Strict):
    """Overrides applied with ``--profile NAME``."""

    scale: float = Field(default=1.0, gt=0)
    seed: int | None = None
    counts: dict[str, int] = Field(default_factory=dict)


class Config(_Strict):
    version: Literal[1] = 1
    database: DatabaseSection = Field(default_factory=DatabaseSection)
    generation: GenerationSection = Field(default_factory=GenerationSection)
    safety: SafetySection = Field(default_factory=SafetySection)
    #: Every table, the ones listed under "tables", or an explicit list of names.
    include: Literal["all", "listed"] | list[str] = "all"
    exclude: list[str] = Field(default_factory=list)
    tables: dict[str, TableRule] = Field(default_factory=dict)
    profiles: dict[str, Profile] = Field(default_factory=dict)

    def with_profile(self, name: str) -> Config:
        if name not in self.profiles:
            known = ", ".join(sorted(self.profiles)) or "none are defined"
            raise ConfigError(f"Unknown profile '{name}'.", suggestion=f"Available: {known}.")
        profile = self.profiles[name]
        result = self.model_copy(deep=True)

        def scaled(count: int) -> int:
            return max(1, round(count * profile.scale)) if count else 0

        result.generation.default_count = scaled(result.generation.default_count)
        if profile.seed is not None:
            result.generation.seed = profile.seed
        for rule in result.tables.values():
            if rule.count is not None:
                rule.count = scaled(rule.count)
        for table, count in profile.counts.items():
            result.tables.setdefault(table, TableRule()).count = count
        return result


def parse_config(data: Any, *, source: str = "configuration") -> Config:
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{source}: expected a mapping at the top level.")
    try:
        return Config.model_validate(data)
    except ValidationError as exc:
        lines = []
        for error in exc.errors(include_url=False, include_input=False):
            where = ".".join(str(part) for part in error["loc"]) or "(top level)"
            lines.append(f"  - {where}: {error['msg'].removeprefix('Value error, ')}")
        raise ConfigError(f"{source} is not valid:\n" + "\n".join(lines)) from None


def load_config(path: Path) -> Config:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"Configuration file not found: {path}", suggestion="Create one with: schemaviz init"
        ) from None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        raise ConfigError(f"{path} is not valid YAML{where}.") from None
    return parse_config(data, source=str(path))


def resolve_url(config: Config, *, url: str | None = None, url_env: str | None = None) -> str:
    """Find the database URL: explicit option, named variable, then configuration."""
    if url:
        return url
    if url_env is None and config.database.url:
        return config.database.url
    name = url_env or config.database.url_env
    value = os.environ.get(name)
    if not value:
        raise ConfigError(
            f"No database URL: environment variable {name} is not set.",
            suggestion=f"Set {name}, or pass --url-env NAME or --url URL.",
        )
    return value
