"""Decide whether a database may be written to.

The guard is deliberately conservative: a target that looks like production is
refused, and an unknown remote host must be named explicitly.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .adapters.base import Target
from .errors import SafetyError

_PRODUCTION = {"prod", "prd", "production", "live", "master"}
_ENVIRONMENT_VARIABLES = (
    "SCHEMAVIZ_ENV", "APP_ENV", "ENVIRONMENT", "ENV", "NODE_ENV", "RAILS_ENV", "RACK_ENV",
    "DJANGO_ENV", "FLASK_ENV", "ASPNETCORE_ENVIRONMENT", "SPRING_PROFILES_ACTIVE", "VERCEL_ENV",
)  # fmt: skip
_LOCAL = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


@dataclass
class Assessment:
    #: Signs of production. Any of them blocks writes.
    production_signs: list[str] = field(default_factory=list)
    #: A remote host that nobody has confirmed yet.
    unconfirmed_host: str | None = None

    @property
    def allowed(self) -> bool:
        return not self.production_signs and self.unconfirmed_host is None


def _words(text: str) -> set[str]:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return {re.sub(r"\d+$", "", w) for w in re.split(r"[^a-z0-9]+", spaced.lower()) if w}


def assess(
    target: Target,
    *,
    allowed_hosts: Iterable[str] = (),
    environment: Mapping[str, str] | None = None,
) -> Assessment:
    env = os.environ if environment is None else environment
    result = Assessment()
    parts = {
        "host": target.host,
        "database": target.database,
        "schema": target.schema,
        "user": target.user,
    }
    for label, value in parts.items():
        found = _words(value or "") & _PRODUCTION
        # "master" is SQL Server's system database, and never a place for test data either.
        if found:
            result.production_signs.append(f"the {label} name '{value}' contains '{min(found)}'")
    for name in _ENVIRONMENT_VARIABLES:
        value = env.get(name, "")
        if _words(value) & (_PRODUCTION - {"master"}):
            result.production_signs.append(f"the environment variable {name} is '{value}'")
    host = (target.host or "").lower()
    local = not host or host in _LOCAL or host.startswith("/")
    if not local and host not in {h.lower() for h in allowed_hosts}:
        result.unconfirmed_host = target.host
    return result


def require_writable(assessment: Assessment, target: Target) -> None:
    if assessment.production_signs:
        raise SafetyError(
            "Refusing to write: this looks like a production database.\n"
            + "\n".join(f"  - {sign}" for sign in assessment.production_signs),
            suggestion="There is no override. Use a development or test database, or export "
            "the data with: schemaviz generate --format sql",
        )
    if assessment.unconfirmed_host:
        raise SafetyError(
            f"Refusing to write to the remote host '{assessment.unconfirmed_host}' "
            "without confirmation.",
            suggestion="If it is a development or test server, add it to 'safety.allowed_hosts' "
            f"in schemaviz.yaml or pass --allow-host {assessment.unconfirmed_host}",
        )


def require_confirmation(target: Target, confirm: str | None) -> None:
    """The caller must name the database it intends to change."""
    if confirm != target.database:
        given = "nothing" if confirm is None else repr(confirm)
        raise SafetyError(
            f"Not confirmed: expected the database name '{target.database}', got {given}.",
            suggestion=f"Pass --confirm {target.database} to write to it.",
        )
