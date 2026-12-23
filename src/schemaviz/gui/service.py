"""What the interface can do, independent of HTTP."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .. import __version__
from ..config import Config, parse_config
from ..core.generators import registry
from ..core.graph import fk_is_nullable
from ..core.model import DatabaseSchema
from ..core.planner import DISTRIBUTIONS, Plan
from ..core.validate import Report
from ..errors import CancelledError, ConfigError, SchemaVizError
from ..export import FORMATS, plain
from ..sdk import SchemaViz
from .store import Store, clean_profile, profile_url

Body = dict[str, Any]


@dataclass
class Job:
    id: str
    kind: str
    total: int
    done: int = 0
    table: str = ""
    status: str = "running"  # "done", "failed" or "cancelled"
    result: Body | None = None
    error: Body | None = None
    started: float = field(default_factory=time.monotonic)
    seconds: float = 0.0
    cancel: threading.Event = field(default_factory=threading.Event)

    def as_dict(self) -> Body:
        running = self.status == "running"
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "total": self.total,
            "done": self.done,
            "table": self.table,
            "seconds": round(time.monotonic() - self.started if running else self.seconds, 2),
            "result": self.result,
            "error": self.error,
        }


def describe_error(exc: Exception) -> Body:
    if isinstance(exc, SchemaVizError):
        return {"message": exc.message, "suggestion": exc.suggestion}
    return {"message": f"Unexpected error: {type(exc).__name__}", "suggestion": None}


def describe_schema(schema: DatabaseSchema) -> Body:
    tables = []
    for table in schema.tables.values():
        single_unique = {k.columns for k in table.all_unique_keys}
        references: dict[str, list[str]] = {}
        for fk in table.foreign_keys:
            for column, target in zip(fk.columns, fk.ref_columns, strict=True):
                references.setdefault(column, []).append(f"{fk.ref_table}.{target}")
        tables.append(
            {
                "name": table.name,
                "primary_key": list(table.primary_key),
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type_name,
                        "kind": c.kind.value,
                        "nullable": c.nullable,
                        "primary": c.name in table.primary_key,
                        "unique": (c.name,) in single_unique,
                        "references": references.get(c.name, []),
                        "filled_by": "database"
                        if c.auto or c.generated
                        else "default"
                        if c.has_default
                        else "",
                        "values": list(c.enum_values),
                    }
                    for c in table.columns
                ],
                "foreign_keys": [
                    {
                        "columns": list(fk.columns),
                        "table": fk.ref_table,
                        "ref_columns": list(fk.ref_columns),
                        "name": fk.name,
                        "optional": fk_is_nullable(table, fk),
                        # One child per parent only when a unique key covers the reference.
                        "one_to_one": any(
                            set(k.columns) <= set(fk.columns) for k in table.all_unique_keys
                        ),
                    }
                    for fk in table.foreign_keys
                ],
                "unique_keys": [
                    {"columns": list(k.columns), "name": k.name}
                    for k in table.all_unique_keys
                    if not k.primary
                ],
                "checks": [{"name": c.name, "sql": c.sql} for c in table.checks],
                "notes": list(table.notes),
            }
        )
    return {
        "dialect": schema.dialect,
        "name": schema.name,
        "notes": list(schema.notes),
        "tables": tables,
        "counts": {
            "tables": len(tables),
            "columns": sum(len(t.columns) for t in schema.tables.values()),
            "relationships": sum(len(t.foreign_keys) for t in schema.tables.values()),
            "constraints": sum(
                len(t.checks) + len(t.all_unique_keys) for t in schema.tables.values()
            ),
        },
    }


def describe_plan(plan: Plan) -> Body:
    return {
        "order": list(plan.order),
        "total_rows": plan.total_rows,
        "estimated_bytes": plan.estimated_bytes,
        "ok": not plan.errors,
        "issues": [
            {
                "severity": i.severity,
                "table": i.table,
                "column": i.column,
                "message": i.message,
                "suggestion": i.suggestion,
            }
            for i in plan.issues
        ],
        "tables": {
            name: {
                "count": item.count,
                "use_existing": item.use_existing,
                "columns": {
                    c.column.name: {
                        "role": c.role,
                        "generator": c.generator,
                        "params": {k: plain(v) for k, v in c.params.items()},
                        "source": c.source,
                        "null_probability": c.null_probability,
                    }
                    for c in item.columns.values()
                },
            }
            for name, item in plan.tables.items()
        },
    }


def describe_report(report: Report) -> Body:
    data = report.as_dict()
    for check, result in zip(data["checks"], report.results, strict=True):
        check["example"] = result.example
    return data


class Service:
    """One user, one open connection at a time."""

    def __init__(self, store: Store | None = None) -> None:
        self.store = store or Store()
        self.viz: SchemaViz | None = None
        self.profile: Body | None = None
        self.version = ""
        self.jobs: dict[str, Job] = {}
        #: Passwords typed during this session. They exist only in memory.
        self._passwords: dict[str, str] = {}
        self._lock = threading.RLock()

    # -- state ---------------------------------------------------------------
    def state(self, _: Body) -> Body:
        return {
            "version": __version__,
            "connection": self._connection(),
            "profiles": self.store.profiles(),
            "activity": self.store.activity(),
            "folder": str(Path.cwd()),
            "running": next((j.id for j in self.jobs.values() if j.status == "running"), None),
        }

    def _connection(self) -> Body | None:
        viz, profile = self.viz, self.profile
        if viz is None or profile is None:
            return None
        target = viz.target
        assessment = viz.assess()
        return {
            "profile": profile["id"],
            "name": profile["name"],
            "dialect": target.dialect,
            "host": target.host,
            "database": target.database,
            "schema": viz.schema.name if target.dialect != "sqlite" else None,
            "description": target.describe(),
            "version": self.version,
            "production_signs": assessment.production_signs,
            "remote_host": assessment.unconfirmed_host,
            "counts": describe_schema(viz.schema)["counts"],
        }

    def _open(self) -> SchemaViz:
        if self.viz is None:
            raise ConfigError("Connect to a database first.")
        return self.viz

    # -- connections ---------------------------------------------------------
    def _connect(self, body: Body) -> tuple[Body, SchemaViz, str | None]:
        profile = clean_profile(body)
        password = body.get("password") or self._passwords.get(profile["id"])
        viz = SchemaViz(profile_url(profile, password), Config(), schema=profile["schema"] or None)
        return profile, viz, password

    def test_connection(self, body: Body) -> Body:
        _, viz, _password = self._connect(body)
        with viz:
            version = viz.adapter.server_version()
            schemas = [] if viz.target.dialect == "sqlite" else viz.adapter.schema_names()
            return {
                "description": viz.target.describe(),
                "version": version,
                "schemas": schemas,
                "production_signs": viz.assess().production_signs,
            }

    def save_profile(self, body: Body) -> Body:
        profile = self.store.save_profile(body)
        if body.get("password"):
            self._passwords[profile["id"]] = str(body["password"])
        return profile

    def delete_profile(self, body: Body) -> Body:
        id_ = str(body.get("id"))
        self.store.delete_profile(id_)
        self._passwords.pop(id_, None)
        if self.profile and self.profile["id"] == id_:
            self.disconnect({})
        return {}

    def connect(self, body: Body) -> Body:
        self._refuse_while_running()
        saved = self.store.profile(str(body.get("id")))
        profile, viz, password = self._connect({**saved, "password": body.get("password")})
        try:
            version = viz.adapter.server_version()
            viz.inspect()
        except BaseException:
            viz.close()
            raise
        with self._lock:
            if self.viz is not None:
                self.viz.close()
            self.viz, self.profile, self.version = viz, profile, version
            if password:
                self._passwords[profile["id"]] = password
        return self.state({})

    def disconnect(self, _: Body) -> Body:
        self._refuse_while_running()
        with self._lock:
            if self.viz is not None:
                self.viz.close()
            self.viz = self.profile = None
        return self.state({})

    # -- schema and plans ----------------------------------------------------
    def schema(self, body: Body) -> Body:
        viz = self._open()
        if body.get("refresh"):
            self._refuse_while_running()
            viz.inspect()
        return describe_schema(viz.schema)

    def generators(self, _: Body) -> Body:
        specs = [registry.spec(name) for name in registry.names()]
        return {
            "distributions": list(DISTRIBUTIONS),
            "generators": [
                {
                    "name": s.name,
                    "doc": s.doc,
                    "params": list(s.params),
                    "required": list(s.required),
                    "open": s.open_params,
                }
                for s in specs
            ],
        }

    def _variant(self, body: Body) -> SchemaViz:
        """The open connection with the settings of the workspace."""
        viz = self._open()
        config = parse_config(body.get("settings") or {}, source="The settings")
        variant = viz.with_options()
        variant.config = config
        return variant

    def plan(self, body: Body) -> Body:
        return describe_plan(self._variant(body).plan())

    def preview(self, body: Body) -> Body:
        limit = max(1, min(200, int(body.get("limit") or 20)))
        samples = self._variant(body).preview(limit)
        return {
            "tables": {
                name: {
                    "columns": list(rows[0]) if rows else [],
                    "rows": [[plain(v) for v in row.values()] for row in rows],
                }
                for name, rows in samples.items()
            }
        }

    def export_config(self, body: Body) -> Body:
        config = parse_config(body.get("settings") or {}, source="The settings")
        data = config.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        data.pop("database", None)
        text = yaml.safe_dump({"version": 1, **data}, sort_keys=False, allow_unicode=True)
        return {"yaml": text}

    def import_config(self, body: Body) -> Body:
        try:
            data = yaml.safe_load(str(body.get("yaml") or ""))
        except yaml.YAMLError:
            raise ConfigError("This is not valid YAML.") from None
        config = parse_config(data, source="The configuration")
        settings = config.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        settings.pop("database", None)
        settings.pop("version", None)
        return {"settings": settings}

    # -- jobs ----------------------------------------------------------------
    def _refuse_while_running(self) -> None:
        if any(j.status == "running" for j in self.jobs.values()):
            raise ConfigError(
                "Another run is in progress.", suggestion="Wait for it, or cancel it."
            )

    def start_job(self, body: Body) -> Body:
        kind = str(body.get("kind"))
        actions = {"generate": self._generate, "apply": self._apply, "verify": self._verify}
        if kind not in actions:
            raise ConfigError(f"Unknown action '{kind}'.")
        with self._lock:
            self._refuse_while_running()
            viz = self._variant(body)
            if kind != "verify":
                viz.plan().raise_for_errors()
            job = Job(uuid.uuid4().hex[:12], kind, viz.plan().total_rows if kind != "verify" else 0)
            work = actions[kind](job, viz, body)
            self.jobs = {job.id: job, **dict(list(self.jobs.items())[:20])}
        threading.Thread(target=self._run, args=(job, viz, work), daemon=True).start()
        return job.as_dict()

    def _run(self, job: Job, viz: SchemaViz, work: Callable[[], Body]) -> None:
        status = "done"
        try:
            job.result = work()
        except CancelledError as exc:
            status, job.error = "cancelled", describe_error(exc)
        except Exception as exc:
            status, job.error = "failed", describe_error(exc)
        job.seconds = time.monotonic() - job.started
        self.store.record(
            {
                "kind": job.kind,
                "status": status,
                "target": viz.target.describe(),
                "rows": (job.result or {}).get("rows", 0),
                "seconds": round(job.seconds, 2),
                "seed": viz.config.generation.seed,
                "message": (job.error or {}).get("message"),
            }
        )
        job.status = status  # last, because the browser stops asking once it changes

    def _progress(self, job: Job) -> Callable[[str, int], None]:
        def advance(table: str, rows: int) -> None:
            if job.cancel.is_set():
                raise CancelledError("The run was cancelled. Nothing was kept.")
            job.table = table
            job.done += rows

        return advance

    def _generate(self, job: Job, viz: SchemaViz, body: Body) -> Callable[[], Body]:
        format_ = str(body.get("format") or "json")
        if format_ not in FORMATS:
            raise ConfigError(f"Unknown format '{format_}'.")
        folder = Path(str(body.get("folder") or "schemaviz-data")).expanduser().resolve()

        def work() -> Body:
            report = viz.generate(
                folder,
                format=format_,
                overwrite=bool(body.get("overwrite")),
                progress=self._progress(job),
            )
            return {
                "rows": sum(report.counts.values()),
                "folder": str(folder),
                "report": describe_report(report),
            }

        return work

    def _apply(self, job: Job, viz: SchemaViz, body: Body) -> Callable[[], Body]:
        host = viz.target.host
        if body.get("allow_host") and body["allow_host"] == host:
            viz.config.safety.allowed_hosts.append(str(host))
        confirm = str(body.get("confirm") or "")
        viz.check_writable(confirm)

        def work() -> Body:
            result = viz.apply(confirm=confirm, progress=self._progress(job))
            return {
                "rows": sum(result.inserted.values()),
                "inserted": result.inserted,
                "totals": result.totals,
            }

        return work

    def _verify(self, job: Job, viz: SchemaViz, body: Body) -> Callable[[], Body]:
        def work() -> Body:
            report = viz.verify()
            return {"rows": sum(report.counts.values()), "report": describe_report(report)}

        return work

    def job(self, body: Body) -> Body:
        found = self.jobs.get(str(body.get("id")))
        if found is None:
            raise ConfigError("This run is no longer available.")
        return found.as_dict()

    def cancel_job(self, body: Body) -> Body:
        found = self.jobs.get(str(body.get("id")))
        if found is not None:
            found.cancel.set()
        return {}

    def close(self) -> None:
        """Stop a running job, so that its transaction is rolled back, and disconnect."""
        for job in self.jobs.values():
            job.cancel.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and any(
            j.status == "running" for j in self.jobs.values()
        ):
            time.sleep(0.05)
        if self.viz is not None:
            self.viz.close()
