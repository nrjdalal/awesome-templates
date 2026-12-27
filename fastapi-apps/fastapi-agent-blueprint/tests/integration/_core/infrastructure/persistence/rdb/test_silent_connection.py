"""A connection that goes silent must not hold its caller (#504, #505).

The proxy stands for a network device that drops a connection without closing it: it
goes on reading what both sides send and passes nothing on. It can also hold everything
back for a while, like a server that is too busy to answer. The limits are shortened here;
``test_database_config`` pins the real ones.
"""

import asyncio
import contextlib
import os
import socket
import stat
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.pool import QueuePool

from src._core.exceptions.base_exception import BaseCustomException
from src._core.infrastructure.persistence.rdb import bounded_connection
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from src._core.infrastructure.persistence.rdb.exceptions import DatabaseException
from tests.db_server import ENGINE, server_options

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(ENGINE == "sqlite", reason="needs a database server"),
]

SLEEP = "SELECT pg_sleep(:s)" if ENGINE == "postgresql" else "SELECT sleep(:s)"
# Far above the shortened limits, far below the real ones.
PATIENCE = 6


class Proxy:
    def __init__(self) -> None:
        self.opened = 0
        self.port = 0
        self._held: set[int] = set()
        self._go_on = asyncio.Event()
        self._dropped: set[int] = set()
        self._tasks: set[asyncio.Task] = set()

    async def start(self, host: str, port: int) -> int:
        self._target = (host, port)
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    def drop_open_connections(self) -> None:
        self._dropped = set(range(self.opened + 1))

    def hold_open_connections(self) -> None:
        self._held = set(range(self.opened + 1))

    def go_on(self) -> None:
        self._go_on.set()

    async def _serve(self, reader: Any, writer: Any) -> None:
        self.opened += 1
        number = self.opened
        server_reader, server_writer = await asyncio.open_connection(*self._target)
        for source, sink in ((reader, server_writer), (server_reader, writer)):
            task = asyncio.create_task(self._copy(number, source, sink))
            self._tasks.add(task)

    async def _copy(self, number: int, source: Any, sink: Any) -> None:
        try:
            while data := await source.read(65536):
                if number in self._held:
                    await self._go_on.wait()
                if number not in self._dropped:
                    sink.write(data)
                    await sink.drain()
        except OSError:
            pass
        finally:
            if number not in self._dropped:
                sink.close()

    async def stop(self) -> None:
        self._server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


@pytest.fixture(autouse=True)
def short_limits(monkeypatch) -> None:
    monkeypatch.setattr(bounded_connection, "CONNECT_LIMIT", 0.5)
    monkeypatch.setattr(bounded_connection, "PING_LIMIT", 0.5)
    monkeypatch.setattr(bounded_connection, "CLOSE_LIMIT", 0.2)
    monkeypatch.setattr(bounded_connection, "ANSWER_LIMIT", 1)


def _database(port: int) -> Database:
    config = DatabaseConfig.from_env("prod", ENGINE)
    if ENGINE == "postgresql":
        config.connect_args |= {"timeout": 0.5, "command_timeout": 1}
    options = server_options() | {"database_host": "127.0.0.1", "database_port": port}
    return Database(**options, config=config)


@pytest_asyncio.fixture
async def proxy() -> AsyncIterator[Proxy]:
    proxy = Proxy()
    yield proxy
    await proxy.stop()


@pytest_asyncio.fixture
async def database(proxy: Proxy) -> AsyncIterator[Database]:
    server = server_options()
    database = _database(
        await proxy.start(server["database_host"], server["database_port"])
    )
    yield database
    await database.dispose()


async def _finish[T](work: Callable[[], Awaitable[T]]) -> T:
    """Not ``wait_for``: that one waits for its task to accept the cancellation."""
    task = asyncio.ensure_future(work())
    done, _ = await asyncio.wait([task], timeout=PATIENCE)
    assert done, f"still waiting after {PATIENCE} seconds"
    return await task


async def _select_one(database: Database) -> int:
    async with database.session() as session:
        return (await session.execute(text("SELECT 1"))).scalar_one()


def _sockets_to(port: int) -> int:
    """The connections to the proxy that this process holds open."""
    count = 0
    for name in os.listdir("/dev/fd"):
        # Closed since, or a socket without a peer.
        with contextlib.suppress(OSError):
            if not stat.S_ISSOCK(os.fstat(int(name)).st_mode):
                continue
            with socket.socket(fileno=os.dup(int(name))) as copy:
                peer = copy.getpeername()
            count += isinstance(peer, tuple) and peer[1] == port
    return count


async def _only_the_pool_is_open(database: Database, proxy: Proxy) -> bool:
    """No connection that the pool gave up is left. Closing may take a moment."""
    pool = database.async_engine.pool
    assert isinstance(pool, QueuePool)
    for _ in range(40):
        if _sockets_to(proxy.port) == pool.checkedin():
            return True
        await asyncio.sleep(0.05)
    return False


async def _fill_pool(database: Database, connections: int) -> None:
    async def hold() -> None:
        async with database.session() as session:
            await session.execute(text(SLEEP), {"s": 0.3})

    await asyncio.gather(*(hold() for _ in range(connections)))


async def test_the_next_query_replaces_a_connection_that_died_in_the_pool(
    database: Database, proxy: Proxy
):
    await _select_one(database)
    proxy.drop_open_connections()

    assert await _finish(lambda: _select_one(database)) == 1
    assert await _only_the_pool_is_open(database, proxy)


async def test_one_dead_connection_renews_the_whole_pool(
    database: Database, proxy: Proxy, monkeypatch
):
    ping, failed = bounded_connection._ping, []

    async def count_failures(connection: Any) -> None:
        try:
            await ping(connection)
        except TimeoutError:
            failed.append(connection)
            raise

    monkeypatch.setattr(bounded_connection, "_ping", count_failures)
    await _fill_pool(database, 3)
    assert proxy.opened == 3
    proxy.drop_open_connections()

    for _ in range(3):
        assert await _finish(lambda: _select_one(database)) == 1

    assert len(failed) == 1
    assert await _only_the_pool_is_open(database, proxy)


async def test_a_server_that_answers_too_late_keeps_no_session(
    database: Database, proxy: Proxy
):
    await _select_one(database)
    proxy.hold_open_connections()

    assert await _finish(lambda: _select_one(database)) == 1
    proxy.go_on()

    assert await _only_the_pool_is_open(database, proxy)


async def test_a_statement_that_cannot_be_sent_leaves_no_connection_open(
    database: Database, proxy: Proxy
):
    async def send() -> None:
        async with database.session() as session:
            await session.execute(text("SELECT 1"))
            proxy.hold_open_connections()
            # More than the buffers of the network take.
            value = {"v": "x" * 20_000_000}
            await session.execute(text("SELECT length(:v)"), value)

    with pytest.raises(DatabaseException):
        await _finish(send)
    assert await _finish(lambda: _select_one(database)) == 1
    assert await _only_the_pool_is_open(database, proxy)


async def test_a_caller_that_gives_up_is_released(database: Database, proxy: Proxy):
    await _select_one(database)
    proxy.drop_open_connections()

    async def give_up() -> None:
        async with asyncio.timeout(0.2):
            await _select_one(database)

    with pytest.raises(TimeoutError):
        await _finish(give_up)


async def test_an_error_of_the_application_survives_a_dead_connection(
    database: Database, proxy: Proxy
):
    """The rollback fails too, and must neither hang nor replace the error."""

    async def fail() -> None:
        async with database.session() as session:
            await session.execute(text("SELECT 1"))
            proxy.drop_open_connections()
            raise BaseCustomException(404, "not found", "NOT_FOUND")

    with pytest.raises(BaseCustomException, match="not found"):
        await _finish(fail)
    assert await _finish(lambda: _select_one(database)) == 1
    assert await _only_the_pool_is_open(database, proxy)


async def test_a_cancelled_caller_is_told_so_on_a_dead_connection(
    database: Database, proxy: Proxy
):
    async def give_up() -> None:
        async with asyncio.timeout(0.2) as limit:
            async with database.session() as session:
                await session.execute(text("SELECT 1"))
                proxy.drop_open_connections()
                await asyncio.sleep(PATIENCE)
        assert limit.expired()

    # Not the error of the rollback, which has another message.
    with pytest.raises(TimeoutError) as caught:
        await _finish(give_up)
    assert isinstance(caught.value.__cause__, asyncio.CancelledError)


@pytest.mark.skipif(ENGINE != "mysql", reason="aiomysql only")
async def test_saying_goodbye_does_not_wait_for_a_full_buffer(
    database: Database, proxy: Proxy
):
    await _select_one(database)
    async with database.async_engine.connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection
        assert driver
        proxy.hold_open_connections()
        driver.write_packet(b"x" * 10_000_000)

        await _finish(driver.ensure_closed)

        assert _sockets_to(proxy.port) == 0


async def test_a_connection_that_dies_between_two_statements(
    database: Database, proxy: Proxy
):
    async def two_statements() -> None:
        async with database.session() as session:
            await session.execute(text("SELECT 1"))
            proxy.drop_open_connections()
            await session.execute(text("SELECT 1"))

    with pytest.raises(DatabaseException):
        await _finish(two_statements)
    assert await _finish(lambda: _select_one(database)) == 1
    assert await _only_the_pool_is_open(database, proxy)


async def test_a_connection_that_dies_before_the_commit(
    database: Database, proxy: Proxy
):
    async def commit() -> None:
        async with database.session() as session:
            await session.execute(text("SELECT 1"))
            proxy.drop_open_connections()
            await session.commit()

    with pytest.raises(DatabaseException):
        await _finish(commit)
    assert await _finish(lambda: _select_one(database)) == 1


async def test_a_query_without_an_answer_ends(database: Database):
    async def slow() -> None:
        async with database.session() as session:
            await session.execute(text(SLEEP), {"s": PATIENCE * 2})

    with pytest.raises(DatabaseException):
        await _finish(slow)
    assert await _finish(lambda: _select_one(database)) == 1


async def test_a_server_that_never_answers_the_login():
    async def say_nothing(reader: Any, _writer: Any) -> None:
        await reader.read()

    server = await asyncio.start_server(say_nothing, "127.0.0.1", 0)
    database = _database(server.sockets[0].getsockname()[1])

    with pytest.raises(DatabaseException):
        await _finish(lambda: _select_one(database))
    await database.dispose()
    server.close()
