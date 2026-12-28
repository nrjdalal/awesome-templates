"""Which TLS mode a connection gets."""

import os
from pathlib import Path

import certifi
import pytest

from src._core.database_ssl import resolve_ssl_mode
from tests.support.container_env import boot_fails, resolve_in_env


@pytest.fixture(autouse=True)
def no_driver_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PGSSLMODE", raising=False)


@pytest.fixture
def ca() -> str:
    return certifi.where()


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_only_strict_environments_require_tls_by_default(engine: str):
    for env in ("stg", "prod"):
        assert resolve_ssl_mode(engine, env, None, None) == "require"
        assert resolve_ssl_mode(engine, env, "", "") == "require"
    for env in ("quickstart", "local", "dev"):
        assert resolve_ssl_mode(engine, env, None, None) is None


@pytest.mark.parametrize("env", ["local", "prod"])
@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_the_setting_decides(engine: str, env: str, ca: str):
    assert resolve_ssl_mode(engine, env, "disable", None) == "disable"
    assert resolve_ssl_mode(engine, env, "Require", None) == "require"
    assert resolve_ssl_mode(engine, env, "verify-ca", ca) == "verify-ca"
    assert resolve_ssl_mode(engine, env, "verify-full", ca) == "verify-full"


def test_postgresql_follows_its_own_variable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PGSSLMODE", "verify-full")

    assert resolve_ssl_mode("postgresql", "prod", None, None) is None
    assert resolve_ssl_mode("postgresql", "prod", "require", None) == "require"
    assert resolve_ssl_mode("mysql", "prod", None, None) == "require"

    monkeypatch.setenv("PGSSLMODE", "")
    assert resolve_ssl_mode("postgresql", "prod", None, None) == "require"


def test_sqlite_has_no_mode():
    assert resolve_ssl_mode("sqlite", "prod", None, None) is None
    assert resolve_ssl_mode("sqlite", "prod", "require", None) is None


@pytest.mark.parametrize(
    ("mode", "path", "message"),
    [
        ("prefer", None, "Unknown DATABASE_SSL_MODE 'prefer'"),
        ("verify-ca", None, "verify-ca needs DATABASE_SSL_CA"),
        ("verify-full", "", "verify-full needs DATABASE_SSL_CA"),
        ("verify-full", "/no/such/ca.pem", "names no file"),
        ("require", "/some/ca.pem", "has no effect"),
        (None, "/some/ca.pem", "has no effect"),
    ],
)
def test_settings_that_do_not_fit_are_refused(
    mode: str | None, path: str | None, message: str
):
    with pytest.raises(ValueError, match=message):
        resolve_ssl_mode("postgresql", "local", mode, path)


@pytest.mark.parametrize(
    ("content", "rights"),
    [
        ("", 0o600),
        ("top secret, not PEM", 0o600),
        pytest.param(
            "unreadable",
            0o000,
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root reads anything"),
        ),
    ],
    ids=["empty", "not-pem", "unreadable"],
)
def test_a_ca_file_that_is_of_no_use_is_refused(
    tmp_path: Path, content: str, rights: int
):
    file = tmp_path / "ca.pem"
    file.write_text(content)
    file.chmod(rights)

    with pytest.raises(ValueError, match="DATABASE_SSL_CA cannot be read") as refused:
        resolve_ssl_mode("postgresql", "local", "verify-ca", str(file))

    assert "secret" not in str(refused.value)


@pytest.mark.slow
def test_the_settings_reach_the_connection(ca: str):
    probe = """
        config = container.db_config()
        result = [config.ssl_mode, config.ssl_ca]
    """
    server = {"DATABASE_ENGINE": "postgresql"}

    assert resolve_in_env(server, probe) == [None, None]
    assert resolve_in_env(
        {**server, "DATABASE_SSL_MODE": "verify-full", "DATABASE_SSL_CA": ca}, probe
    ) == ["verify-full", ca]


@pytest.mark.slow
def test_the_application_does_not_start_with_settings_that_do_not_fit():
    error = boot_fails(
        {"DATABASE_ENGINE": "postgresql", "DATABASE_SSL_MODE": "verify-full"}
    )

    assert error
    assert "[database_ssl_mode] DATABASE_SSL_MODE=verify-full needs" in error
