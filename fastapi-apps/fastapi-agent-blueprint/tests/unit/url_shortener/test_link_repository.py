from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, event, select

from examples.url_shortener.infrastructure.database.models.link_model import LinkModel
from examples.url_shortener.infrastructure.repositories import link_repository
from src._core.infrastructure.persistence.rdb.exceptions import DatabaseException

_CUTOFF = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
async def repository(test_db, monkeypatch):
    monkeypatch.setattr(link_repository, "_DELETE_BATCH_SIZE", 2)
    cutoff = _CUTOFF.replace(tzinfo=None)
    expiries = {
        **{f"old-{i}": cutoff - timedelta(days=1) for i in range(5)},
        "at-cutoff": cutoff,
        "fresh": cutoff + timedelta(days=1),
        "permanent": None,
    }
    async with test_db.session() as session:
        session.add_all(
            LinkModel(short_code=code, target_url="https://example.com", expires_at=at)
            for code, at in expiries.items()
        )
        await session.commit()

    yield link_repository.LinkRepository(test_db)

    async with test_db.session() as session:
        await session.execute(delete(LinkModel))
        await session.commit()


async def test_delete_expired_counts_all_batches_and_keeps_other_links(
    repository, test_db
):
    assert await repository.delete_expired(_CUTOFF) == 5
    assert await repository.delete_expired(_CUTOFF) == 0

    async with test_db.session() as session:
        remaining = await session.scalars(select(LinkModel.short_code))
        assert set(remaining) == {"at-cutoff", "fresh", "permanent"}


async def test_delete_expired_keeps_committed_batch_on_interruption(
    repository, test_db
):
    deletes = 0

    def fail_second_delete(_conn, _cursor, statement, *_args):
        nonlocal deletes
        if statement.startswith("DELETE"):
            deletes += 1
            if deletes == 2:
                raise RuntimeError("statement timeout")

    engine = test_db.async_engine.sync_engine
    event.listen(engine, "before_cursor_execute", fail_second_delete)
    try:
        with pytest.raises(DatabaseException):
            await repository.delete_expired(_CUTOFF)
    finally:
        event.remove(engine, "before_cursor_execute", fail_second_delete)

    # The first two deletions survived. A retry only has three left to do.
    assert await repository.delete_expired(_CUTOFF) == 3
