"""The database server that ``TEST_DB_*`` points the tests at."""

import os
from typing import Any

from src._core.infrastructure.persistence.rdb.database import create_sync_dsn

ENGINE = os.environ.get("TEST_DB_ENGINE", "sqlite").lower()

# What the official images use when only a password is set. MySQL's has no database
# for tests then.
_DEFAULTS = {
    "postgresql": {"user": "postgres", "port": "5432", "name": "postgres"},
    "mysql": {"user": "root", "port": "3306", "name": ""},
}
# The tests drop every table of the application, and ``mysql.user`` holds the accounts
# of the server.
_MYSQL_SYSTEM_SCHEMAS = ("mysql", "sys", "information_schema", "performance_schema")

if ENGINE not in ("sqlite", *_DEFAULTS):
    raise ValueError(f"Unknown TEST_DB_ENGINE {ENGINE!r}")


def server_options(engine: str = ENGINE) -> dict[str, Any]:
    """``Database`` arguments for the server under test. Not for SQLite."""
    options = _options(engine)
    name = options["database_name"]
    if engine == "mysql" and not name:
        raise ValueError(
            "TEST_DB_NAME must name a MySQL database for the tests, which drop its tables"
        )
    if engine == "mysql" and name.lower() in _MYSQL_SYSTEM_SCHEMAS:
        raise ValueError(
            f"TEST_DB_NAME={name} is a system schema of MySQL; the tests would drop"
            " its tables"
        )
    return options


def login_options(engine: str = ENGINE) -> dict[str, Any]:
    """The same for tests that only log in. On MySQL they select no database."""
    options = _options(engine)
    return options | {"database_name": ""} if engine == "mysql" else options


def _options(engine: str) -> dict[str, Any]:
    defaults = _DEFAULTS[engine]
    return {
        "database_engine": engine,
        "database_user": os.environ.get("TEST_DB_USER", defaults["user"]),
        "database_password": os.environ.get("TEST_DB_PASSWORD", "postgres"),
        "database_host": os.environ.get("TEST_DB_HOST", "localhost"),
        "database_port": int(os.environ.get("TEST_DB_PORT", defaults["port"])),
        "database_name": os.environ.get("TEST_DB_NAME", defaults["name"]).strip(),
    }


def sync_dsn(options: dict[str, Any]) -> str:
    """The URL for ``create_engine`` from the same options."""
    options = dict(options)
    return create_sync_dsn(engine=options.pop("database_engine"), **options)
