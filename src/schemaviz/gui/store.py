"""Connection profiles and recent activity on disk. Passwords are never stored."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.engine import URL

from ..adapters.factory import ADAPTERS
from ..errors import ConfigError

MAX_ACTIVITY = 50
_FIELDS = ("name", "dialect", "host", "port", "database", "username", "schema", "url_env")


def home() -> Path:
    """The folder for settings. ``SCHEMAVIZ_HOME`` overrides it."""
    if custom := os.environ.get("SCHEMAVIZ_HOME"):
        return Path(custom)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home())
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "schemaviz"


def clean_profile(data: dict[str, Any]) -> dict[str, Any]:
    """Validate a profile and drop everything that must not be stored."""
    profile = {k: str(data.get(k) or "").strip() for k in _FIELDS}
    if not profile["url_env"]:
        if profile["dialect"] not in ADAPTERS:
            raise ConfigError("Choose a database type.")
        if not profile["database"]:
            label = "file" if profile["dialect"] == "sqlite" else "database name"
            raise ConfigError(f"Enter the {label}.")
        if profile["port"] and not profile["port"].isdigit():
            raise ConfigError("The port must be a number.")
    profile["name"] = (
        profile["name"] or profile["url_env"] or Path(profile["database"]).name or "Connection"
    )
    profile["id"] = str(data.get("id") or uuid.uuid4().hex[:12])
    return profile


def profile_url(profile: dict[str, Any], password: str | None) -> str:
    """Build the URL. Special characters are escaped by SQLAlchemy."""
    if profile["url_env"]:
        value = os.environ.get(profile["url_env"])
        if not value:
            raise ConfigError(
                f"The environment variable {profile['url_env']} is not set.",
                suggestion="Set it in the terminal where you start SchemaViz, then start it again.",
            )
        return value
    if profile["dialect"] == "sqlite":
        return URL.create("sqlite", database=profile["database"]).render_as_string(False)
    url = URL.create(
        profile["dialect"],
        username=profile["username"] or None,
        password=password or None,
        host=profile["host"] or "localhost",
        port=int(profile["port"]) if profile["port"] else None,
        database=profile["database"],
    )
    return url.render_as_string(hide_password=False)


class Store:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or home()
        self._lock = threading.Lock()

    def _read(self, name: str) -> list[dict[str, Any]]:
        try:
            data = json.loads((self.folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    def _write(self, name: str, data: list[dict[str, Any]]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.folder, prefix=name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
            os.replace(temporary, self.folder / name)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise

    def profiles(self) -> list[dict[str, Any]]:
        complete = [{**dict.fromkeys(_FIELDS, ""), **p} for p in self._read("connections.json")]
        return [p for p in complete if p.get("id")]

    def profile(self, id_: str) -> dict[str, Any]:
        for item in self.profiles():
            if item["id"] == id_:
                return item
        raise ConfigError("This connection no longer exists.")

    def save_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        profile = clean_profile(data)
        with self._lock:
            others = [p for p in self.profiles() if p["id"] != profile["id"]]
            self._write(
                "connections.json", sorted([*others, profile], key=lambda p: p["name"].lower())
            )
        return profile

    def delete_profile(self, id_: str) -> None:
        with self._lock:
            self._write("connections.json", [p for p in self.profiles() if p["id"] != id_])

    def activity(self) -> list[dict[str, Any]]:
        return self._read("activity.json")

    def record(self, entry: dict[str, Any]) -> None:
        entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
        with self._lock:
            self._write("activity.json", [entry, *self.activity()][:MAX_ACTIVITY])
