"""Limits on how long a database connection may keep its caller waiting (stg, prod).

A network device can drop a connection without telling either side. Nothing answers
from then on, and the drivers wait: asyncpg while it closes the connection, even with
``command_timeout`` set, and aiomysql in every read (#504, #505).

Values are in seconds.
"""

import asyncio
from collections.abc import Coroutine
from typing import Any

import aiomysql
import asyncpg
from pymysql.constants import CR
from pymysql.err import OperationalError
from sqlalchemy import event
from sqlalchemy.exc import InvalidatePoolError
from sqlalchemy.ext.asyncio import AsyncEngine

# Until a new MySQL connection is logged in. aiomysql's own ``connect_timeout`` ends
# with the TCP connection. For PostgreSQL see ``timeout`` in ``config.py``.
CONNECT_LIMIT = 10
# For the check of a connection that leaves the pool.
PING_LIMIT = 5
CLOSE_LIMIT = 2
# For the answer to a MySQL statement. Above the 30 seconds after which the server
# ends a query itself, so that its error arrives and the connection stays usable. For
# PostgreSQL see ``command_timeout`` in ``config.py``.
ANSWER_LIMIT = 35


class BoundedPostgresConnection(asyncpg.Connection):
    async def close(self, *, timeout: float | None = None) -> None:
        # The parent first waits, without a limit, for the server to confirm that a
        # timed-out query was cancelled. Once it waits, its own ``abort`` does nothing,
        # so the socket has to be closed here.
        limit = CLOSE_LIMIT if timeout is None else min(timeout, CLOSE_LIMIT)
        try:
            await asyncio.wait_for(super().close(timeout=timeout), limit)
        finally:
            self._transport.abort()


class BoundedMySQLConnection(aiomysql.Connection):
    async def query(self, sql: str | bytes, unbuffered: bool = False) -> Any:
        return await self._bounded(super().query(sql, unbuffered))

    async def commit(self) -> None:
        await self._bounded(super().commit())

    async def rollback(self) -> None:
        await self._bounded(super().rollback())

    def close(self) -> None:
        writer = self._writer
        super().close()
        # The socket stays open until everything is sent, and the server may have
        # stopped reading.
        if writer and writer.transport.get_write_buffer_size():
            writer.transport.abort()

    async def ensure_closed(self) -> None:
        try:
            await asyncio.wait_for(super().ensure_closed(), CLOSE_LIMIT)
        except TimeoutError:
            self.close()

    async def _bounded[T](self, answer: Coroutine[Any, Any, T]) -> T:
        try:
            return await asyncio.wait_for(answer, ANSWER_LIMIT)
        except TimeoutError:
            # The late answer would be read as the answer to the next statement.
            self.close()
            raise OperationalError(
                CR.CR_SERVER_LOST, f"No answer within {ANSWER_LIMIT} seconds"
            ) from None


async def _connect_mysql(**options: Any) -> aiomysql.Connection:
    connection = BoundedMySQLConnection(**options)
    try:
        # What ``aiomysql.connect`` does, which offers no way to name the class.
        await asyncio.wait_for(connection._connect(), CONNECT_LIMIT)
    except TimeoutError:
        connection.close()
        raise OperationalError(
            CR.CR_CONN_HOST_ERROR, f"Not logged in within {CONNECT_LIMIT} seconds"
        ) from None
    return connection


def bounded_connect_args(engine: str) -> dict[str, Any]:
    """The ``connect_args`` that make the async driver use the classes above."""
    if engine == "postgresql":
        return {"connection_class": BoundedPostgresConnection}
    return {"async_creator_fn": _connect_mysql}


async def _ping(connection: Any) -> None:
    async with asyncio.timeout(PING_LIMIT):
        if isinstance(connection, aiomysql.Connection):
            await connection.ping(reconnect=False)
        else:
            # Without a prepared statement, which a pooler like PgBouncer can lose.
            await connection.execute("SELECT 1")


def replace_silent_connections(engine: AsyncEngine) -> None:
    """Check a connection when it leaves the pool; renew the pool if it is dead.

    Does the work of ``pool_pre_ping``, which has no limit of its own and which passes
    a timeout on to the caller instead of connecting again.
    """

    def mark_as_new(_connection: Any, record: Any) -> None:
        record.info["new"] = True

    def check(connection: Any, record: Any, _proxy: Any) -> None:
        if record.info.pop("new", False):
            return
        try:
            connection.run_async(_ping)
        except Exception as error:
            # The other connections took the same path. Checking each of them would
            # cost a request the full limit every time.
            raise InvalidatePoolError() from error

    event.listen(engine.sync_engine, "connect", mark_as_new)
    event.listen(engine.sync_engine, "checkout", check)
