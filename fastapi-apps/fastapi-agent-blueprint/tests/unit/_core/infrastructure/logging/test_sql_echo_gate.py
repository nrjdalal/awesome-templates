"""SQL and its bound values reach the log only while database echo is on.

``configure_logging`` used to give ``sqlalchemy.engine`` the root ``LOG_LEVEL``.
SQLAlchemy logs statements and bound values at INFO, so the default level turned
SQL logging on in every environment, whatever ``DATABASE_ECHO`` said.
"""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator

import pytest
import structlog
from sqlalchemy import text

from src._core.infrastructure.logging.configure import configure_logging
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from tests.support.container_env import resolve_in_env

_BOUND_VALUE = "bound-value-marker"
# Checked on its own: with echo off the value is hidden even in a logged
# statement, so its absence alone would not show that no SQL was logged.
_STATEMENT = "echo_probe_statement"
_SQL_LOGGERS = ("sqlalchemy.engine", "sqlalchemy.engine.Engine", "aiosqlite")


@pytest.fixture
def fresh_sql_loggers() -> Iterator[None]:
    """Start from a new process's logger levels, and leave none behind."""
    loggers = [logging.getLogger(name) for name in _SQL_LOGGERS]
    before = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.NOTSET)
    yield
    for logger, level in zip(loggers, before, strict=True):
        logger.setLevel(level)
    structlog.reset_defaults()
    logging.basicConfig(force=True)


def _database(*, echo: bool) -> Database:
    return Database(
        database_engine="sqlite",
        database_user="",
        database_password="",
        database_host="",
        database_port=0,
        database_name=":memory:",
        config=DatabaseConfig(echo=echo),
    )


async def _records_of_one_query(database: Database) -> list[dict]:
    """Run one query and return the log records with its SQL or bound value."""
    buffer = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    try:
        async with database.async_engine.connect() as connection:
            await connection.execute(
                text(f"SELECT :value AS {_STATEMENT}"), {"value": _BOUND_VALUE}
            )
    finally:
        await database.dispose()
    records = [json.loads(line) for line in buffer.getvalue().splitlines()]
    return [
        record
        for record in records
        if _STATEMENT in record["event"] or _BOUND_VALUE in record["event"]
    ]


@pytest.mark.parametrize("database_first", [False, True])
@pytest.mark.parametrize("log_level", ["DEBUG", "INFO", "WARNING"])
class TestEchoAloneDecides:
    async def _run(self, *, echo: bool, log_level: str, database_first: bool):
        if database_first:
            database = _database(echo=echo)
            configure_logging(log_level=log_level, json_logs=True)
        else:
            configure_logging(log_level=log_level, json_logs=True)
            database = _database(echo=echo)
        return await _records_of_one_query(database)

    async def test_echo_off_logs_neither_sql_nor_value(
        self, fresh_sql_loggers: None, log_level: str, database_first: bool
    ):
        records = await self._run(
            echo=False, log_level=log_level, database_first=database_first
        )
        assert records == []

    async def test_echo_on_logs_the_sql_and_the_value_once(
        self, fresh_sql_loggers: None, log_level: str, database_first: bool
    ):
        records = await self._run(
            echo=True, log_level=log_level, database_first=database_first
        )
        assert {record["logger"] for record in records} == {"sqlalchemy.engine.Engine"}
        logged = "".join(record["event"] for record in records)
        assert logged.count(_STATEMENT) == 1
        assert logged.count(_BOUND_VALUE) == 1


_SERVER = """
from src._apps.server.app import app
core = app.state.container.core_container()
"""
_WORKER = """
import src._apps.worker.app
from src._apps.worker.broker import container as core
"""


@pytest.mark.slow
@pytest.mark.parametrize("boot", [_SERVER, _WORKER], ids=["server", "worker"])
def test_the_booted_process_logs_no_sql_with_echo_off(boot: str):
    """The same promise through each process's real bootstrap order.

    The second query runs with the logger raised by hand: it shows that the
    probe would have seen the statement if the process had logged it. The value
    stays hidden even then, because the engine was created with echo off.
    """
    out = resolve_in_env(
        {
            "DATABASE_ECHO": "false",
            "LOG_LEVEL": "INFO",
            "ADMIN_BOOTSTRAP_ENABLED": "false",
        },
        f"""
import io
import logging
{boot}
from sqlalchemy import text

engine = core.database().engine


def logged():
    buffer = io.StringIO()
    logging.getLogger().handlers[0].setStream(buffer)
    with engine.connect() as connection:
        connection.execute(
            text("SELECT :value AS {_STATEMENT}"), {{"value": "{_BOUND_VALUE}"}}
        )
    output = buffer.getvalue()
    return [output.count("{_STATEMENT}"), output.count("{_BOUND_VALUE}")]


echo_off = logged()
logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
result = {{"echo_off": echo_off, "control": logged()}}
""",
    )
    assert out == {"echo_off": [0, 0], "control": [1, 0]}
