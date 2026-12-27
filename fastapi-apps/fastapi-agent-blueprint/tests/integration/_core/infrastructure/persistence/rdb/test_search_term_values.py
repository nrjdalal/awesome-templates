"""Every term the rule accepts is one the database takes, and each it refuses
never reaches it (#511). CI runs this on SQLite and on PostgreSQL."""

import pytest
import pytest_asyncio
from sqlalchemy import String, insert, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src._core.exceptions.base_exception import BaseCustomException
from src._core.infrastructure.persistence.rdb.search import contains_ignore_case

_ACCEPTED = {
    "longest": "a" * 255,
    # Escaping doubles these: the longest pattern a term can become.
    "longest, percent": "%" * 255,
    "longest, underscore": "_" * 255,
    "longest, escape character": "/" * 255,
    "longest, four bytes each": "\U0001f600" * 255,
    "hangul": "홍길동",
    "other control characters": "a\tb\nc",
}
_REFUSED = {
    "too long": "a" * 256,
    "far too long": "a" * 50_000,
    "nul": "ki\x00m",
    "high surrogate": "\ud800",
    "low surrogate": "kim\udfff",
}


# A base of its own: the shared metadata creates and drops the whole schema.
class _Base(DeclarativeBase):
    pass


class _Row(_Base):
    __tablename__ = "search_term_value"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))


@pytest_asyncio.fixture
async def rows(test_db):
    async with test_db.async_engine.begin() as connection:
        await connection.run_sync(_Base.metadata.create_all)
        await connection.execute(
            insert(_Row), [{"name": name} for name in _ACCEPTED.values()]
        )
    yield test_db
    async with test_db.async_engine.begin() as connection:
        await connection.run_sync(_Base.metadata.drop_all)


async def _search(database, term: str) -> list[str]:
    async with database.session() as session:
        statement = select(_Row.name).where(contains_ignore_case(_Row.name, term))
        return list((await session.execute(statement)).scalars())


@pytest.mark.parametrize("term", _ACCEPTED.values(), ids=_ACCEPTED)
async def test_an_accepted_term_finds_its_row(rows, term):
    assert await _search(rows, term) == [term]


async def test_an_empty_term_finds_every_row(rows):
    assert len(await _search(rows, "")) == len(_ACCEPTED)


@pytest.mark.parametrize("term", _REFUSED.values(), ids=_REFUSED)
async def test_a_refused_term_is_a_400(rows, term):
    with pytest.raises(BaseCustomException) as raised:
        await _search(rows, term)

    assert raised.value.status_code == 400
    assert raised.value.error_code == "INVALID_SEARCH_TERM"
