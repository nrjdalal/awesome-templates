"""A cancelled SQLite write must not keep the file locked (#509)."""

from __future__ import annotations

import asyncio
import gc
import sqlite3
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import event, select

from src._core.infrastructure.admin.audit.models.audit_log_model import AdminAuditLog
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Base, Database
from src._core.infrastructure.persistence.rdb.sqlite_connection import (
    LockReleasingConnection,
)
from src.ai_usage.infrastructure.database.models.ai_usage_model import AiUsageModel
from src.ai_usage.infrastructure.repositories.ai_usage_repository import (
    AiUsageRepository,
)
from tests.factories.ai_usage_factory import make_create_ai_usage_request

Write = Callable[[Database, str], Awaitable[object]]


async def _write_usage(database: Database, name: str) -> None:
    await AiUsageRepository(database=database).insert_usage_once(
        entity=make_create_ai_usage_request(call_id=name)
    )


async def _write_audit(database: Database, name: str) -> None:
    async with database.session() as session:
        session.add(
            AdminAuditLog(
                admin_username=name, action="LOGIN", domain="auth", result="SUCCESS"
            )
        )
        await session.commit()


@pytest.fixture
def _no_garbage_collection():
    """The collector used to free the file, so it must not run here."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()


@pytest.mark.usefixtures("_no_garbage_collection")
@pytest.mark.parametrize(
    ("write", "stored"),
    [
        pytest.param(_write_usage, AiUsageModel.call_id, id="usage-ledger"),
        pytest.param(_write_audit, AdminAuditLog.admin_username, id="another-table"),
    ],
)
async def test_the_next_write_succeeds_after_a_cancelled_one(tmp_path, write, stored):
    path = tmp_path / "app.db"
    database = Database("sqlite", "", "", "", 0, str(path), config=DatabaseConfig())
    async with database.async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    inserting = asyncio.Event()

    def on_execute(_conn, _cursor, statement, *_args) -> None:
        if statement.startswith("INSERT"):
            inserting.set()

    event.listen(database.async_engine.sync_engine, "before_cursor_execute", on_execute)
    other_process = sqlite3.connect(path, isolation_level=None)
    try:
        other_process.execute("BEGIN IMMEDIATE")
        cancelled = asyncio.create_task(write(database, "cancelled"))
        await asyncio.wait_for(inserting.wait(), 5)
        await asyncio.sleep(0.1)  # the INSERT now waits for the lock in its thread
        cancelled.cancel()
        await asyncio.sleep(0)
        other_process.execute("ROLLBACK")
        with pytest.raises(asyncio.CancelledError):
            await cancelled

        await write(database, "later")

        async with database.async_session_factory() as session:
            assert (await session.execute(select(stored))).scalars().all() == ["later"]
    finally:
        other_process.close()
        await database.dispose()


def test_close_releases_the_file_while_a_statement_is_open(tmp_path):
    path = tmp_path / "app.db"
    connection = sqlite3.connect(path, factory=LockReleasingConnection)
    connection.execute("CREATE TABLE item (id INTEGER PRIMARY KEY, name TEXT)")
    unfinished = connection.cursor()
    unfinished.execute("INSERT INTO item (name) VALUES ('a') RETURNING id")

    connection.close()

    with sqlite3.connect(path, timeout=0) as other:
        other.execute("INSERT INTO item (name) VALUES ('b')")
    assert other.execute("SELECT name FROM item").fetchall() == [("b",)]
    other.close()
