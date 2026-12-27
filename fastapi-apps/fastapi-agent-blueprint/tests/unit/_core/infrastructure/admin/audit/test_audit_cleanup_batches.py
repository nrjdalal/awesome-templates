"""The retention cleanup keeps what it has done when it is interrupted (#510)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, event, func, select

from src._core.infrastructure.admin.audit import AdminAuditLogRepository
from src._core.infrastructure.admin.audit import repository as repository_module
from src._core.infrastructure.admin.audit.models.audit_log_model import AdminAuditLog
from src._core.infrastructure.persistence.rdb.exceptions import DatabaseException

_CUTOFF = datetime(2001, 1, 1)


@pytest.fixture
async def seven_expired_and_two_recent(test_db, monkeypatch):
    monkeypatch.setattr(repository_module, "_DELETE_BATCH_SIZE", 3)
    created = [_CUTOFF - timedelta(days=day) for day in range(1, 8)]
    created += [_CUTOFF, _CUTOFF + timedelta(days=1)]
    async with test_db.async_session_factory() as session:
        await session.execute(delete(AdminAuditLog))
        session.add_all(
            AdminAuditLog(
                admin_username="batch",
                action="UPDATE",
                domain="user",
                result="SUCCESS",
                created_at=at,
            )
            for at in created
        )
        await session.commit()
    yield test_db
    async with test_db.async_session_factory() as session:
        await session.execute(delete(AdminAuditLog))
        await session.commit()


async def _count(database) -> int:
    async with database.async_session_factory() as session:
        return (
            await session.execute(select(func.count(AdminAuditLog.id)))
        ).scalar_one()


async def test_a_backlog_larger_than_a_batch_is_removed(seven_expired_and_two_recent):
    database = seven_expired_and_two_recent

    assert await AdminAuditLogRepository(database).delete_older_than(_CUTOFF) == 7

    assert await _count(database) == 2


async def test_an_interrupted_run_keeps_its_batches(seven_expired_and_two_recent):
    database = seven_expired_and_two_recent
    repository = AdminAuditLogRepository(database)
    deletes = 0

    def fail_the_second_delete(_conn, _cursor, statement, *_args) -> None:
        nonlocal deletes
        if statement.startswith("DELETE"):
            deletes += 1
            if deletes == 2:
                raise RuntimeError("statement timeout")

    engine = database.async_engine.sync_engine
    event.listen(engine, "before_cursor_execute", fail_the_second_delete)
    try:
        with pytest.raises(DatabaseException):
            await repository.delete_older_than(_CUTOFF)
    finally:
        event.remove(engine, "before_cursor_execute", fail_the_second_delete)
    assert await _count(database) == 6

    assert await repository.delete_older_than(_CUTOFF) == 4
    assert await _count(database) == 2
