"""Reproducer for unclosed SQLite aiosqlite worker threads on cancellation (#556).

SQLAlchemy's SQLite dialect connects a new ``aiosqlite.Connection`` in
``_ConnectionRecord.__connect()``, sets ``self.dbapi_connection``, and then
runs the ``connect`` event hook (``set_regexp`` -> ``create_function``) outside
the ``try/except BaseException`` block that guards ``pool._invoke_creator``.

If the calling task is cancelled while ``on_connect`` is awaiting SQLite setup,
``CancelledError`` (a ``BaseException``) unwinds before ``_create_connection()``
hands the record to ``QueuePool``. ``Database.dispose()`` has no reference to the
orphaned connection, and exception frames keep the ``_ConnectionRecord`` /
``AsyncAdapt_aiosqlite_connection`` cycle alive until a full GC run—so the
non-daemon ``_connection_worker_thread`` stays running with no file lock held
and can prevent process exit.

By contrast, a double cancellation after ``aiosqlite.Connection.close()`` starts
still executes ``self.stop()`` inside ``Connection.close()``'s ``finally:``
block and terminates the worker thread.
"""

import asyncio
import gc
import threading
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from sqlalchemy import text

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from tests.db_server import ENGINE

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(ENGINE != "sqlite", reason="SQLite-specific aiosqlite behavior"),
]


def _live_aiosqlite_worker_threads() -> set[threading.Thread]:
    """Return live background worker threads spawned by ``aiosqlite``."""
    return {
        thread
        for thread in threading.enumerate()
        if thread.is_alive()
        and getattr(getattr(thread, "_target", None), "__name__", "")
        == "_connection_worker_thread"
    }


def _stop_connections_for_threads(threads: set[threading.Thread]) -> None:
    """Stop open ``aiosqlite.Connection`` proxies owning ``threads`` so pytest exits."""
    if not threads:
        return
    for obj in gc.get_objects():
        if isinstance(obj, aiosqlite.Connection) and obj._thread in threads:
            obj.stop()


@pytest.mark.parametrize("cancel_count", [1, 2])
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Cancellation during SQLite on_connect (create_function) leaves the "
        "aiosqlite worker thread alive after Database.dispose() (#556)."
    ),
)
async def test_cancel_during_on_connect_leaks_worker_thread(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cancel_count: int,
) -> None:
    """Cancelling during SQLite ``on_connect`` leaks a worker thread past ``dispose()``."""
    baseline_threads = _live_aiosqlite_worker_threads()
    entered_create_function = asyncio.Event()
    orig_create_function = aiosqlite.Connection.create_function

    async def hooked_create_function(
        self: aiosqlite.Connection, *args: Any, **kwargs: Any
    ) -> Any:
        entered_create_function.set()
        return await orig_create_function(self, *args, **kwargs)

    monkeypatch.setattr(aiosqlite.Connection, "create_function", hooked_create_function)

    db = Database(
        database_engine="sqlite",
        database_user="",
        database_password="",
        database_host="",
        database_port=0,
        database_name=str(tmp_path / f"connect-cancel-{cancel_count}.db"),
        config=DatabaseConfig(),
    )

    async def run_query() -> None:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))

    task = asyncio.create_task(run_query())
    await entered_create_function.wait()
    task.cancel()
    if cancel_count == 2:
        await asyncio.sleep(0)
        task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    await db.dispose()
    await asyncio.sleep(0.05)
    leaked = _live_aiosqlite_worker_threads() - baseline_threads
    try:
        assert not leaked
    finally:
        _stop_connections_for_threads(leaked)
        await asyncio.sleep(0.05)
        gc.collect()


async def test_double_cancel_while_closing_does_not_leak_worker_thread(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second cancel during ``aiosqlite.Connection.close()`` still stops the thread."""
    baseline_threads = _live_aiosqlite_worker_threads()
    entered_close = asyncio.Event()
    entered_overflow_query = asyncio.Event()
    orig_close = aiosqlite.Connection.close

    async def hooked_close(self: aiosqlite.Connection) -> None:
        entered_close.set()
        await orig_close(self)

    db = Database(
        database_engine="sqlite",
        database_user="",
        database_password="",
        database_host="",
        database_port=0,
        database_name=str(tmp_path / "close-cancel.db"),
        config=DatabaseConfig(),
    )

    # Occupy all 5 default pool slots so the next session uses an overflow
    # connection whose close() runs immediately on session unwind.
    holders_ready = 0
    all_holders_ready = asyncio.Event()

    async def hold_pooled_slot() -> None:
        nonlocal holders_ready
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
            holders_ready += 1
            if holders_ready == 5:
                all_holders_ready.set()
            await asyncio.sleep(5)

    holders = [asyncio.create_task(hold_pooled_slot()) for _ in range(5)]
    await all_holders_ready.wait()

    monkeypatch.setattr(aiosqlite.Connection, "close", hooked_close)

    async def run_overflow_query() -> None:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
            entered_overflow_query.set()
            await asyncio.sleep(5)

    overflow_task = asyncio.create_task(run_overflow_query())
    await entered_overflow_query.wait()
    overflow_task.cancel()
    await entered_close.wait()
    overflow_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await overflow_task

    for holder in holders:
        holder.cancel()
    await asyncio.gather(*holders, return_exceptions=True)

    await db.dispose()
    await asyncio.sleep(0.05)
    leaked = _live_aiosqlite_worker_threads() - baseline_threads
    try:
        assert not leaked
    finally:
        _stop_connections_for_threads(leaked)
        await asyncio.sleep(0.05)
