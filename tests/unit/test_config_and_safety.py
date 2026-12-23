from __future__ import annotations

import pytest

from schemaviz.adapters import Target, open_adapter
from schemaviz.config import load_config, parse_config, resolve_url
from schemaviz.errors import ConfigError, ConnectionFailedError, SafetyError
from schemaviz.export import literal
from schemaviz.safety import assess, require_confirmation, require_writable

SECRET = "hunter2-very-secret"


def target(**extra) -> Target:
    values = {"dialect": "postgresql", "host": "localhost", "port": 5432, "database": "app_dev",
              "schema": None, "user": "app"}  # fmt: skip
    return Target(**{**values, **extra})


# -- configuration -----------------------------------------------------------


def test_errors_name_the_place(tmp_path) -> None:
    path = tmp_path / "c.yaml"
    path.write_text("generation: {sed: 1}\ntables: {users: {count: -1}}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert "generation.sed" in caught.value.message
    assert "tables.users.count" in caught.value.message


def test_password_in_the_file_is_refused_without_echoing_it() -> None:
    with pytest.raises(ConfigError, match="passwords are not allowed") as caught:
        parse_config({"database": {"url": f"postgresql://u:{SECRET}@h/db"}})
    assert SECRET not in caught.value.message


def test_parameters_need_a_generator() -> None:
    with pytest.raises(ConfigError, match="needs a 'generator'"):
        parse_config({"tables": {"t": {"columns": {"c": {"min": 1}}}}})


def test_invalid_yaml(tmp_path) -> None:
    path = tmp_path / "c.yaml"
    path.write_text("a: [1\nb: 2")
    with pytest.raises(ConfigError, match="line 2"):
        load_config(path)


def test_profiles_scale_counts() -> None:
    config = parse_config(
        {
            "tables": {"a": {"count": 50}, "b": {}},
            "profiles": {"big": {"scale": 10, "counts": {"b": 3}}},
        }
    ).with_profile("big")
    assert config.tables["a"].count == 500
    assert config.tables["b"].count == 3
    assert config.generation.default_count == 1000
    with pytest.raises(ConfigError, match="Unknown profile"):
        config.with_profile("nope")


def test_url_precedence(monkeypatch) -> None:
    config = parse_config({"database": {"url": "sqlite:///file.db"}})
    monkeypatch.setenv("OTHER", "sqlite:///other.db")
    assert resolve_url(config) == "sqlite:///file.db"
    assert resolve_url(config, url_env="OTHER") == "sqlite:///other.db"
    assert resolve_url(config, url="sqlite:///x.db", url_env="OTHER") == "sqlite:///x.db"
    with pytest.raises(ConfigError, match="MISSING is not set"):
        resolve_url(config, url_env="MISSING")


# -- production guard --------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {"database": "shop_production"},
        {"database": "prod"},
        {"database": "shopProd"},
        {"host": "db.prod.internal"},
        {"host": "prod1.example.com"},
        {"user": "live-admin"},
        {"schema": "production"},
    ],
)
def test_production_names_are_refused(extra: dict) -> None:
    where = target(**extra)
    result = assess(where, allowed_hosts=[where.host or ""], environment={})
    with pytest.raises(SafetyError, match="looks like a production"):
        require_writable(result, where)


@pytest.mark.parametrize("name", ["products", "delivery", "reproduction_tests", "app_test"])
def test_similar_words_are_not_production(name: str) -> None:
    assert assess(target(database=name), environment={}).allowed


@pytest.mark.parametrize("variable", ["APP_ENV", "NODE_ENV", "RAILS_ENV", "SCHEMAVIZ_ENV"])
def test_production_environment_is_refused(variable: str) -> None:
    assert not assess(target(), environment={variable: "production"}).allowed


def test_remote_host_must_be_named() -> None:
    where = target(host="db.example.com")
    with pytest.raises(SafetyError, match="remote host"):
        require_writable(assess(where, environment={}), where)
    assert assess(where, allowed_hosts=["DB.example.com"], environment={}).allowed


@pytest.mark.parametrize("answer", [None, "", "yes", "APP_DEV"])
def test_confirmation_must_name_the_database(answer: str | None) -> None:
    with pytest.raises(SafetyError):
        require_confirmation(target(), answer)
    require_confirmation(target(), "app_dev")


# -- credentials -------------------------------------------------------------


def test_connection_errors_hide_the_password() -> None:
    adapter = open_adapter(f"postgresql://user:{SECRET}@127.0.0.1:1/db_dev?connect_timeout=2")
    with pytest.raises(ConnectionFailedError) as caught:
        adapter.inspect()
    assert SECRET not in caught.value.message
    assert SECRET not in adapter.target.describe()


def test_scrub_covers_encoded_and_query_passwords() -> None:
    adapter = open_adapter("mssql://u:p%40ss%2Fw0rd@h/db?password=other-secret")
    text = adapter.scrub("p@ss/w0rd p%40ss%2Fw0rd other-secret mssql://u:xyz@h")
    for secret in ("p@ss", "p%40ss", "other-secret", "xyz"):
        assert secret not in text


@pytest.mark.parametrize("url", ["", "not a url", f"://u:{SECRET}@", "oracle://u@h/d"])
def test_invalid_urls(url: str) -> None:
    with pytest.raises(ConnectionFailedError) as caught:
        open_adapter(url)
    assert SECRET not in caught.value.message


# -- SQL literals ------------------------------------------------------------


def test_literals_cannot_escape_their_quotes() -> None:
    evil = "x'); DROP TABLE users; --"
    assert literal(evil, "postgresql") == "'x''); DROP TABLE users; --'"
    assert literal("a\\'; DROP", "mysql") == "'a\\\\''; DROP'"
    assert literal("é", "mssql") == "N'é'"
    assert literal(b"\x01\xff", "postgresql") == "'\\x01ff'"
    assert literal(True, "sqlite") == "1"
    assert literal(True, "postgresql") == "TRUE"
    assert literal(None, "mysql") == "NULL"
