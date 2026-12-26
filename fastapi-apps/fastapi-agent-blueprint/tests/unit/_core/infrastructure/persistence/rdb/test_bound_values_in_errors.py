"""With SQL echo off, a failed query must leave no bound value in a log.

The engine under test is ``TEST_DB_ENGINE``: SQLite by default, PostgreSQL in
the CI ``postgresql`` job, where the driver messages really quote values. With
``TEST_DB_ENGINE=mysql`` the same cases run against a local MySQL.
"""

import asyncio
import io
import logging
import os
import traceback
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import Column, Connection, Enum, MetaData, Table, text
from sqlalchemy.exc import DBAPIError, IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncConnection

from src._core.infrastructure.persistence.rdb import bound_value_redaction
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from src._core.infrastructure.persistence.rdb.exceptions import DatabaseException

ENGINE = os.environ.get("TEST_DB_ENGINE", "sqlite").lower()
SECRET = "s3cret"
EMAIL = f"{SECRET}@example.com"

on_sqlite = pytest.mark.skipif(ENGINE != "sqlite", reason="SQLite only")
on_postgresql = pytest.mark.skipif(ENGINE != "postgresql", reason="PostgreSQL only")
on_mysql = pytest.mark.skipif(ENGINE != "mysql", reason="MySQL only")
on_server = pytest.mark.skipif(ENGINE == "sqlite", reason="needs a database server")

DROP = ("DROP TABLE IF EXISTS bv_child", "DROP TABLE IF EXISTS bv_parent")
CREATE = (
    "CREATE TABLE bv_parent (id INTEGER PRIMARY KEY, email VARCHAR(40) NOT NULL,"
    " amount INTEGER, CONSTRAINT bv_parent_email_key UNIQUE (email))",
    "CREATE TABLE bv_child (id INTEGER PRIMARY KEY, email VARCHAR(40),"
    " CONSTRAINT bv_child_email_fkey FOREIGN KEY (email)"
    " REFERENCES bv_parent (email)"
    + (" DEFERRABLE INITIALLY IMMEDIATE)" if ENGINE == "postgresql" else ")"),
)

UNIQUE = ("INSERT INTO bv_parent (id, email) VALUES (2, :v)", {"v": EMAIL})
FOREIGN_KEY = ("INSERT INTO bv_child (id, email) VALUES (1, :v)", {"v": SECRET})
NOT_NULL = (
    "INSERT INTO bv_parent (id, email, amount) VALUES (:v, NULL, 1)",
    {"v": 987123},
)
FORMAT = (
    "SELECT CAST(CAST(:v AS VARCHAR(40)) AS INTEGER)"
    if ENGINE == "postgresql"
    else "INSERT INTO bv_parent (id, email, amount) VALUES (3, 'x', :v)",
    {"v": SECRET},
)
NO_TABLE = ("SELECT * FROM bv_missing WHERE email = :v", {"v": EMAIL})

VALUES = (SECRET, "987123")


def _database(*, echo: bool = False, name: str) -> Database:
    server = ENGINE != "sqlite"
    default_port = "3306" if ENGINE == "mysql" else "5432"
    return Database(
        database_engine=ENGINE,
        database_user=os.environ.get("TEST_DB_USER", "postgres"),
        database_password=os.environ.get("TEST_DB_PASSWORD", "postgres"),
        database_host=os.environ.get("TEST_DB_HOST", "localhost") if server else "",
        database_port=int(os.environ.get("TEST_DB_PORT", default_port)),
        database_name=name,
        config=DatabaseConfig(echo=echo),
    )


@pytest.fixture
def database_name(tmp_path) -> str:
    if ENGINE == "sqlite":
        return str(tmp_path / "bound_values.db")
    return os.environ.get("TEST_DB_NAME", "postgres")


@pytest_asyncio.fixture
async def database(database_name: str) -> AsyncGenerator[Database, None]:
    db = _database(name=database_name)
    async with db.async_engine.begin() as conn:
        for ddl in (*DROP, *CREATE):
            await conn.execute(text(ddl))
        await conn.execute(
            text("INSERT INTO bv_parent (id, email) VALUES (1, :v)"), {"v": EMAIL}
        )
    yield db
    async with db.async_engine.begin() as conn:
        for ddl in DROP:
            await conn.execute(text(ddl))
    await db.dispose()


type Work = Callable[[Connection], Any]


def _run(statement: str, parameters: dict[str, Any]) -> Work:
    def work(conn: Connection) -> None:
        if ENGINE == "sqlite":
            conn.execute(text("PRAGMA foreign_keys=ON"))
        conn.execute(text(statement), parameters)

    return work


async def _fail_async(db: Database, work: Work) -> Exception:
    with pytest.raises(Exception) as caught:
        async with db.async_engine.connect() as conn:
            await conn.run_sync(work)
    return caught.value


async def _fail_sync(db: Database, work: Work) -> Exception:
    def run() -> None:
        with db.engine.connect() as conn:
            work(conn)

    with pytest.raises(Exception) as caught:
        await asyncio.to_thread(run)
    return caught.value


type Fail = Callable[[Database, Work], Awaitable[Exception]]


@pytest.fixture(params=[_fail_async, _fail_sync], ids=["async", "sync"])
def fail(request) -> Fail:
    return request.param


def _logged(exc: Exception) -> str:
    """Everything ``logger.exception`` writes for ``exc``."""
    stream = io.StringIO()
    logger = logging.Logger("bound-values")
    logger.addHandler(logging.StreamHandler(stream))
    try:
        raise exc
    except Exception:
        logger.exception("query failed: %s", exc)
    return stream.getvalue()


def _assert_no_value(exc: Exception) -> None:
    shown = {
        "str(exc)": str(exc),
        "repr(exc)": repr(exc),
        "str(exc.orig)": str(getattr(exc, "orig", "")),
        "logger.exception": _logged(exc),
    }
    for where, output in shown.items():
        for value in VALUES:
            assert value not in output, f"{where}: {output}"


CASES = {
    "unique": (UNIQUE, IntegrityError),
    "foreign key": (FOREIGN_KEY, IntegrityError),
    "not null": (NOT_NULL, IntegrityError),
    "format": (FORMAT, DBAPIError),
    "missing table": (NO_TABLE, DBAPIError),
}
if ENGINE == "sqlite":
    # SQLite stores text in an INTEGER column.
    del CASES["format"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES)
async def test_failed_statement_shows_no_bound_value(
    database: Database, fail: Fail, case: str
):
    statement, expected_type = CASES[case]

    exc = await fail(database, _run(*statement))

    assert isinstance(exc, expected_type)
    _assert_no_value(exc)
    # What is needed to find the failing query stays.
    assert statement[0].partition(":v")[0] in str(exc)
    assert "driver message hidden" in str(exc)


@on_postgresql
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "sqlstate", "names"),
    [
        ("unique", "23505", ["constraint_name=bv_parent_email_key"]),
        ("foreign key", "23503", ["constraint_name=bv_child_email_fkey"]),
        ("not null", "23502", ["table_name=bv_parent", "column_name=email"]),
        ("format", "22P02", []),
    ],
)
async def test_postgresql_keeps_code_and_names(
    database: Database, fail: Fail, case: str, sqlstate: str, names: list[str]
):
    exc = await fail(database, _run(*CASES[case][0]))

    assert isinstance(exc, DBAPIError)
    assert exc.orig is not None
    assert exc.orig.sqlstate == sqlstate  # type: ignore[attr-defined]
    for item in (f"sqlstate={sqlstate}", *names):
        assert item in str(exc)


@on_postgresql
@pytest.mark.asyncio
async def test_postgresql_error_at_commit_shows_no_value(
    database: Database, fail: Fail
):
    def work(conn: Connection) -> None:
        conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        conn.execute(text(FOREIGN_KEY[0]), FOREIGN_KEY[1])
        conn.commit()

    exc = await fail(database, work)

    assert isinstance(exc, IntegrityError)
    assert "sqlstate=23503" in str(exc)
    _assert_no_value(exc)


@on_postgresql
@pytest.mark.asyncio
async def test_value_refused_by_the_driver_before_sending(database: Database):
    """asyncpg checks types itself; its message quotes the value and it raises
    from a second exception."""
    exc = await _fail_async(
        database, _run("SELECT * FROM bv_parent WHERE id = :v", {"v": SECRET})
    )

    assert isinstance(exc, DBAPIError)
    _assert_no_value(exc)


@on_mysql
@pytest.mark.asyncio
async def test_mysql_keeps_the_error_number(database: Database, fail: Fail):
    exc = await fail(database, _run(*UNIQUE))

    assert isinstance(exc, IntegrityError)
    assert exc.orig is not None
    assert exc.orig.args[0] == 1062
    assert "code=1062" in str(exc)


@on_sqlite
@pytest.mark.asyncio
async def test_sqlite_keeps_the_error_name(database: Database, fail: Fail):
    exc = await fail(database, _run(*UNIQUE))

    assert "code=SQLITE_CONSTRAINT_UNIQUE" in str(exc)


@on_server
@pytest.mark.asyncio
async def test_lost_connection_is_still_detected(
    database: Database, fail: Fail, caplog: pytest.LogCaptureFixture
):
    def work(conn: Connection) -> None:
        if ENGINE == "postgresql":
            own_id = conn.scalar(text("SELECT pg_backend_pid()"))
            kill = f"SELECT pg_terminate_backend({own_id})"
        else:
            own_id = conn.scalar(text("SELECT CONNECTION_ID()"))
            kill = f"KILL {own_id}"
        with database.engine.connect() as other:
            other.execute(text(kill))
        conn.execute(text("SELECT :v"), {"v": SECRET})

    with caplog.at_level(logging.DEBUG, logger="sqlalchemy.pool"):
        exc = await fail(database, work)

    assert "sqlalchemy.pool" in caplog.text
    assert SECRET not in caplog.text  # what the pool logs about the connection
    assert isinstance(exc, DBAPIError)
    assert exc.connection_invalidated
    assert "connection lost" in str(exc)
    _assert_no_value(exc)
    # The pool replaced the dead connection.
    async with database.async_engine.connect() as conn:
        assert await conn.scalar(text("SELECT 1")) == 1


@pytest.mark.asyncio
async def test_transaction_is_rolled_back_and_error_converted(database: Database):
    with pytest.raises(DatabaseException) as caught:
        async with database.session() as session:
            await session.execute(
                text("INSERT INTO bv_parent (id, email) VALUES (7, 'other')")
            )
            await session.execute(text(UNIQUE[0]), UNIQUE[1])

    assert caught.value.status_code == 400
    assert caught.value.error_code == "DB_INTEGRITY_ERROR"
    _assert_no_value(caught.value)
    async with database.session() as session:
        rows = await session.scalar(text("SELECT COUNT(*) FROM bv_parent"))
    assert rows == 1


@pytest.mark.asyncio
async def test_value_refused_by_a_column_type(database: Database, fail: Fail):
    """Not a driver error: SQLAlchemy's ``Enum`` quotes the value itself."""

    colour = Enum("red", name="bv_colour", validate_strings=True)
    table = Table("bv_colours", MetaData(), Column("colour", colour))

    exc = await fail(database, lambda c: c.execute(table.insert(), {"colour": SECRET}))

    assert isinstance(exc, StatementError)
    assert isinstance(exc.orig, LookupError)
    _assert_no_value(exc)


@pytest.mark.asyncio
async def test_error_being_handled_by_the_caller_is_left_alone(
    database: Database, fail: Fail
):
    handled = ValueError("the caller's own message")

    def work(conn: Connection) -> None:
        try:
            raise handled
        except ValueError:
            conn.execute(text(UNIQUE[0]), UNIQUE[1])

    exc = await fail(database, work)

    assert handled.args == ("the caller's own message",)
    _assert_no_value(exc)


def _state(error: Exception) -> list[Any]:
    orig = getattr(error, "orig", None)
    return [
        str(error),
        error.args,
        getattr(error, "statement", None),
        getattr(error, "code", None),
        getattr(orig, "args", None),
    ]


RAW_DUPLICATE = f"INSERT INTO bv_parent (id, email) VALUES (2, '{EMAIL}')"


def _fail_again(conn: Connection) -> None:
    """Some calls below the ``except`` block that is still active."""

    def query() -> None:
        conn.execute(text(NO_TABLE[0]), NO_TABLE[1])

    query()


async def _fail_again_async(conn: AsyncConnection) -> None:
    async def query() -> None:
        await conn.execute(text(NO_TABLE[0]), NO_TABLE[1])

    await query()


async def _fail_twice_async(
    db: Database, other: Database, earlier: str
) -> tuple[Exception, list[Any], Exception]:
    async with db.async_engine.connect() as conn, other.async_engine.connect() as conn2:
        first = conn if earlier == "same connection" else conn2
        try:
            if earlier == "driver alone":
                raw = (await first.get_raw_connection()).driver_connection
                assert raw is not None
                if ENGINE == "mysql":
                    raw = await raw.cursor()
                await raw.execute(RAW_DUPLICATE)
            else:
                await first.execute(text(UNIQUE[0]), UNIQUE[1])
        except Exception as error:
            before = _state(error)
            await first.rollback()
            with pytest.raises(DBAPIError) as caught:
                await _fail_again_async(conn)
            return error, before, caught.value
    raise AssertionError("the first statement did not fail")


async def _fail_twice_sync(
    db: Database, other: Database, earlier: str
) -> tuple[Exception, list[Any], Exception]:
    def run() -> tuple[Exception, list[Any], Exception]:
        with db.engine.connect() as conn, other.engine.connect() as conn2:
            first = conn if earlier == "same connection" else conn2
            try:
                if earlier == "driver alone":
                    raw = first.connection.driver_connection
                    assert raw is not None
                    raw.cursor().execute(RAW_DUPLICATE)
                else:
                    first.execute(text(UNIQUE[0]), UNIQUE[1])
            except Exception as error:
                before = _state(error)
                first.rollback()
                with pytest.raises(DBAPIError) as caught:
                    _fail_again(conn)
                return error, before, caught.value
        raise AssertionError("the first statement did not fail")

    return await asyncio.to_thread(run)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fail_twice", [_fail_twice_async, _fail_twice_sync], ids=["async", "sync"]
)
@pytest.mark.parametrize(
    "earlier", ["same connection", "other engine", "engine with echo", "driver alone"]
)
async def test_failure_while_handling_an_earlier_one_leaves_it_alone(
    database: Database, database_name: str, fail_twice, earlier: str
):
    """``except IntegrityError: await rollback(); await execute(...)``."""
    sql_logger = logging.getLogger("sqlalchemy.engine")
    level = sql_logger.level
    other = _database(echo=earlier == "engine with echo", name=database_name)
    sql_logger.setLevel(level)
    try:
        first, before, second = await fail_twice(database, other, earlier)
    finally:
        await other.dispose()

    assert _state(first) == before
    own_code, earlier_code = {
        "sqlite": ("code=SQLITE_ERROR", "SQLITE_CONSTRAINT"),
        "postgresql": ("sqlstate=42P01", "23505"),
        "mysql": ("code=1146", "1062"),
    }[ENGINE]
    assert own_code in str(second)
    for part in (earlier_code, "UniqueViolation", "IntegrityError", "bv_parent"):
        assert part not in str(second)
    for value in VALUES:
        assert value not in str(second)


@pytest.mark.parametrize("package", ["asyncpg", "psycopg", "aiomysql", "pymysql"])
def test_error_the_driver_handled_itself_is_hidden(package: str):
    """A driver that raises from inside its own ``except``, without ``from``."""
    driver: dict[str, Any] = {"__name__": f"{package}.converters"}
    source = """
def execute(value):
    try:
        int(value)
    except ValueError:
        raise TypeError("cannot convert " + value)
"""
    exec(source, driver)  # noqa: S102

    try:
        raise RuntimeError("the caller's own message")
    except RuntimeError:
        with pytest.raises(TypeError) as caught:
            driver["execute"](SECRET)

    errors = list(bound_value_redaction._errors_of_the_statement(caught.value))
    assert [type(error) for error in errors] == [TypeError, ValueError]


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["_safe_message", "_errors_of_the_statement"])
async def test_a_failing_rewrite_keeps_the_error_type(
    database: Database, fail: Fail, monkeypatch, broken: str
):
    def raise_error(*args, **kwargs):
        raise RuntimeError("rewrite failed")

    monkeypatch.setattr(bound_value_redaction, broken, raise_error)

    exc = await fail(database, _run(*UNIQUE))

    assert type(exc) is IntegrityError
    assert "driver message hidden" in str(exc)
    assert SECRET not in str(exc)
    assert SECRET not in str(exc.orig)


@pytest.mark.asyncio
async def test_with_echo_on_the_message_is_unchanged(
    database: Database, database_name: str, fail: Fail
):
    sql_logger = logging.getLogger("sqlalchemy.engine")
    level = sql_logger.level
    with_echo = _database(echo=True, name=database_name)
    try:
        exc = await fail(with_echo, _run(*UNIQUE))
    finally:
        sql_logger.setLevel(level)
        await with_echo.dispose()

    assert isinstance(exc, IntegrityError)
    assert "driver message hidden" not in str(exc)
    assert EMAIL in str(exc)  # in SQLAlchemy's [parameters: ...]


@pytest.mark.parametrize(
    "error",
    [
        OSError(5, f"cannot send {SECRET}"),
        KeyError(SECRET),
        UnicodeEncodeError("ascii", SECRET + "é", 6, 7, SECRET),
        UnicodeDecodeError("ascii", SECRET.encode() + b"\xe9", 6, 7, SECRET),
    ],
    ids=lambda e: type(e).__name__,
)
def test_types_that_print_their_attributes(error: Exception):
    error.add_note(f"value was {SECRET}")

    bound_value_redaction._replace_message(error, "hidden")

    assert SECRET not in "".join(traceback.format_exception(error))
