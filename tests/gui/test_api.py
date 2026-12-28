"""The interface over HTTP, including attempts to misuse it."""

from __future__ import annotations

import http.client
import json
import sqlite3
import subprocess
import sys
import time
from importlib import resources
from pathlib import Path

import pytest

SECRET = "hunter2-very-secret"


def request(
    gui, method: str, path: str, body: bytes = b"{}", **headers: str
) -> tuple[int, bytes, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", gui.port, timeout=20)
    try:
        connection.request(method, path, body if method == "POST" else None, headers)
        response = connection.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    finally:
        connection.close()


def call(gui, path: str, status: int = 200, **body):
    code, raw, _ = request(
        gui, "POST", f"/api/{path}", json.dumps(body).encode(), **{"X-SchemaViz-Token": gui.token}
    )
    data = json.loads(raw)
    assert code == status, data
    return data if status == 200 else data["error"]


def connect(gui, url: str) -> dict:
    profile = call(
        gui, "connections/save", dialect="sqlite", database=url.removeprefix("sqlite:///")
    )
    return call(gui, "connect", id=profile["id"])


def finish(gui, job: dict) -> dict:
    deadline = time.monotonic() + 30
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        job = call(gui, "jobs/get", id=job["id"])
    return job


def count(url: str, table: str) -> int:
    connection = sqlite3.connect(url.removeprefix("sqlite:///"))
    try:
        return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        connection.close()


# -- access ------------------------------------------------------------------


def test_requests_need_the_token(gui) -> None:
    assert request(gui, "POST", "/api/state")[0] == 401
    assert request(gui, "POST", "/api/state", **{"X-SchemaViz-Token": "wrong"})[0] == 401
    assert request(gui, "GET", "/api/state")[0] == 404
    assert gui.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize(
    "headers", [{"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"Origin": "null"}]
)
def test_other_sites_are_refused_even_with_the_token(gui, headers: dict) -> None:
    for method, path in (("POST", "/api/state"), ("GET", "/")):
        assert request(gui, method, path, **{"X-SchemaViz-Token": gui.token, **headers})[0] == 403


@pytest.mark.parametrize("path", ["/../server.py", "/..%2fserver.py", "/static/app.js", "/nope"])
def test_only_known_files_are_served(gui, path: str) -> None:
    assert request(gui, "GET", path)[0] == 404


def test_pages_are_locked_down(gui) -> None:
    status, body, headers = request(gui, "GET", "/")
    assert status == 200
    assert b"SchemaViz" in body
    assert gui.token.encode() not in body
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "Access-Control-Allow-Origin" not in headers


@pytest.mark.parametrize("body", [b"[]", b"{", b"\xff"])
def test_malformed_requests(gui, body: bytes) -> None:
    token = {"X-SchemaViz-Token": gui.token}
    assert request(gui, "POST", "/api/state", body, **token)[0] == 400
    assert request(gui, "POST", "/api/nope", b"{}", **token)[0] == 404


# -- connections -------------------------------------------------------------


def test_passwords_are_neither_stored_nor_returned(gui, tmp_path) -> None:
    details = {
        "name": "x",
        "dialect": "postgresql",
        "host": "127.0.0.1",
        "port": "1",
        "database": "app_dev",
        "username": "u",
    }
    profile = call(gui, "connections/save", **details, password=SECRET)
    error = call(gui, "connect", 422, id=profile["id"])
    test = call(gui, "connections/test", 422, **details, password=SECRET)
    state = call(gui, "state")
    stored = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "home").iterdir())
    for text in (json.dumps([profile, error, test, state]), stored):
        assert SECRET not in text


def test_connection_profiles(gui, shop, monkeypatch) -> None:
    assert "file" in call(gui, "connections/save", 422, dialect="sqlite")["message"]
    assert (
        "database type" in call(gui, "connections/save", 422, dialect="x", database="y")["message"]
    )
    profile = call(gui, "connections/save", url_env="MY_DB", name="From variable")
    assert "MY_DB is not set" in call(gui, "connect", 422, id=profile["id"])["message"]
    monkeypatch.setenv("MY_DB", shop)
    assert call(gui, "connect", id=profile["id"])["connection"]["counts"]["tables"] == 8
    call(gui, "connections/delete", id=profile["id"])
    state = call(gui, "state")
    assert state["connection"] is None
    assert state["profiles"] == []
    assert call(gui, "schema", 422)["message"].startswith("Connect")


def test_quick_connect(gui, shop, tmp_path) -> None:
    path = shop.removeprefix("sqlite:///")
    for text in (path, f'"{path}"', shop):
        assert call(gui, "connections/quick", text=text)["connection"]["counts"]["tables"] == 8
    assert len(call(gui, "state")["profiles"]) == 1, "connecting again must not add an entry"
    for text in ("", "nope.db", "oracle://u@h/d", "postgresql://u@h/d?sslmode=require"):
        call(gui, "connections/quick", 422, text=text)
    error = call(gui, "connections/quick", 422, text=f"postgresql://u:{SECRET}@127.0.0.1:1/x_dev")
    stored = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "home").iterdir())
    assert SECRET not in json.dumps(error) + stored
    assert len(call(gui, "state")["profiles"]) == 1, "an address that fails is not saved"
    assert call(gui, "mermaid")["text"].startswith("erDiagram")


def test_example_database(gui) -> None:
    packaged = resources.files("schemaviz.gui").joinpath("example.sql").read_text(encoding="utf-8")
    source = Path(__file__).parents[2] / "examples" / "shop.sql"
    assert packaged == source.read_text(encoding="utf-8")
    assert len(call(gui, "example")["tables"]) == 8
    for _ in range(2):
        assert call(gui, "connections/example")["connection"]["name"] == "Example shop"
    assert len(call(gui, "state")["profiles"]) == 1


# -- work --------------------------------------------------------------------


def test_schema_plan_and_preview(gui, shop) -> None:
    connect(gui, shop)
    tables = {t["name"]: t for t in call(gui, "schema")["tables"]}
    assert tables["payments"]["foreign_keys"][0]["one_to_one"] is True
    assert tables["orders"]["foreign_keys"][0]["one_to_one"] is False
    assert tables["users"]["foreign_keys"][0]["optional"] is True

    settings = {
        "generation": {"seed": 3},
        "include": ["payments"],
        "tables": {"payments": {"count": 7}},
    }
    plan = call(gui, "plan", settings=settings)
    assert plan["ok"]
    assert plan["tables"]["payments"]["count"] == 7
    assert "products" not in plan["tables"]
    rows = call(gui, "preview", settings=settings, limit=5)["tables"]["payments"]["rows"]
    assert len(rows) == 5
    assert (
        "count" in call(gui, "plan", 422, settings={"tables": {"users": {"count": -1}}})["message"]
    )
    assert count(shop, "users") == 0


def test_configuration_round_trip(gui) -> None:
    settings = {"generation": {"seed": 9}, "tables": {"users": {"count": 5}}}
    text = call(gui, "config/export", settings=settings)["yaml"]
    assert call(gui, "config/import", yaml=text)["settings"] == settings
    assert "valid YAML" in call(gui, "config/import", 422, yaml="a: [")["message"]
    call(gui, "config/import", 422, yaml="database: {url: 'postgresql://u:p@h/d'}")


def test_insert_needs_the_name_and_is_recorded(gui, shop) -> None:
    connect(gui, shop)
    call(gui, "jobs/start", 422, kind="apply", settings={}, confirm="wrong")
    assert count(shop, "users") == 0
    job = finish(gui, call(gui, "jobs/start", kind="apply", settings={}, confirm="dev.db"))
    assert job["status"] == "done"
    assert job["result"]["rows"] == job["done"] == 800
    assert count(shop, "users") == 100
    report = finish(gui, call(gui, "jobs/start", kind="verify"))["result"]["report"]
    assert report["ok"]
    assert [e["kind"] for e in call(gui, "state")["activity"]] == ["verify", "apply"]


def test_production_is_refused(gui, make_db) -> None:
    url = make_db("CREATE TABLE t (id INTEGER PRIMARY KEY)", name="prod.db")
    assert connect(gui, url)["connection"]["production_signs"]
    error = call(gui, "jobs/start", 422, kind="apply", settings={}, confirm="prod.db")
    assert "production" in error["message"]
    assert count(url, "t") == 0


def test_cancelled_insert_keeps_nothing(gui, shop) -> None:
    connect(gui, shop)
    settings = {"generation": {"default_count": 20000, "batch_size": 100}}
    job = call(gui, "jobs/start", kind="apply", settings=settings, confirm="dev.db")
    assert "in progress" in call(gui, "jobs/start", 422, kind="verify")["message"]
    call(gui, "jobs/cancel", id=job["id"])
    assert finish(gui, job)["status"] == "cancelled"
    assert count(shop, "regions") == count(shop, "users") == 0


def test_export(gui, shop, tmp_path) -> None:
    connect(gui, shop)
    body = {"kind": "generate", "settings": {}, "format": "csv", "folder": str(tmp_path / "out")}
    assert finish(gui, call(gui, "jobs/start", **body))["result"]["report"]["ok"]
    assert (tmp_path / "out" / "users.csv").exists()
    again = finish(gui, call(gui, "jobs/start", **body))
    assert again["status"] == "failed"
    assert "already contains" in again["error"]["message"]


def test_a_closed_page_leaves_no_traceback(gui, capsys) -> None:
    for error, silent in ((ConnectionAbortedError(), True), (ValueError("boom"), False)):
        try:
            raise error
        except Exception:
            gui.handle_error(None, ("127.0.0.1", 1))
        assert (capsys.readouterr().err == "") is silent


def test_every_built_in_generator_has_a_group() -> None:
    script = (
        "from schemaviz.core.generators import registry; from schemaviz.gui.service import GROUP_OF; "
        "print(set(registry.names()) ^ set(GROUP_OF))"
    )  # in a process of its own, because other tests register generators
    command = [sys.executable, "-c", script]
    output = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    assert output.stdout.strip() == "set()"
