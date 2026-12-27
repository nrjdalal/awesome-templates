"""The tests must not drop the tables of a server's own database."""

import pytest

from tests.db_server import login_options, server_options


def test_mysql_needs_a_database_name(monkeypatch: pytest.MonkeyPatch):
    for name in (None, "", " "):
        if name is None:
            monkeypatch.delenv("TEST_DB_NAME", raising=False)
        else:
            monkeypatch.setenv("TEST_DB_NAME", name)
        with pytest.raises(ValueError, match="TEST_DB_NAME must name a MySQL"):
            server_options("mysql")


@pytest.mark.parametrize(
    "name", ["mysql", "MySQL", "sys", "information_schema", "performance_schema"]
)
def test_a_system_schema_of_mysql_is_refused(
    monkeypatch: pytest.MonkeyPatch, name: str
):
    monkeypatch.setenv("TEST_DB_NAME", name)

    with pytest.raises(ValueError, match="is a system schema"):
        server_options("mysql")


def test_other_names_are_used_as_given(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TEST_DB_NAME", "app")

    assert server_options("mysql")["database_name"] == "app"
    assert server_options("postgresql")["database_name"] == "app"
    monkeypatch.delenv("TEST_DB_NAME")
    assert server_options("postgresql")["database_name"] == "postgres"


def test_a_login_selects_no_database_on_mysql(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TEST_DB_NAME", "mysql")

    assert login_options("mysql")["database_name"] == ""
