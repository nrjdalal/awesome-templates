"""Writes on an admin account that hold only while it is the one that was shown."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel
from sqlalchemy import Update, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.admin_identity.domain.dtos.admin_identity_dto import AdminIdentityDTO
from src.admin_identity.infrastructure.repositories.admin_identity_repository import (
    AdminIdentityRepository,
)

_NAME = "acctwrites"


class _Row(BaseModel):
    username: str = _NAME
    full_name: str = "Account"
    email: str = "acctwrites@example.com"
    password: str = "x"
    permissions: list[str] = ["docs", "audit_log"]


@pytest.fixture
def repository(test_db) -> AdminIdentityRepository:
    return AdminIdentityRepository(database=test_db)


@pytest.fixture
async def account(repository):
    created = await repository.insert_data(_Row())
    yield created
    await repository.delete_data_by_username(_NAME)


async def _stored(repository) -> AdminIdentityDTO | None:
    return await repository.select_data_by_username(_NAME)


async def test_the_expected_permissions_are_replaced(repository, account):
    updated = await repository.replace_permissions(
        account.id,
        ["user"],
        username=_NAME,
        expected=["audit_log", "docs"],  # the order does not matter
    )

    assert updated is not None and updated.permissions == ["user"]
    assert await _stored(repository) == updated


@pytest.mark.parametrize(
    ("username", "expected"),
    [(_NAME, ["docs"]), (_NAME, []), ("someone_else", ["docs", "audit_log"])],
)
async def test_nothing_is_stored_when_the_account_is_not_as_expected(
    repository, account, username, expected
):
    result = await repository.replace_permissions(
        account.id, ["user"], username=username, expected=expected
    )

    assert result is None
    assert await _stored(repository) == account


async def test_null_permissions_can_be_replaced(repository, account, test_db):
    async with test_db.session() as session:
        await session.execute(
            text("UPDATE admin_identity SET permissions = NULL WHERE id = :id"),
            {"id": account.id},
        )
        await session.commit()

    updated = await repository.replace_permissions(
        account.id, ["user"], username=_NAME, expected=[]
    )

    assert updated is not None and updated.permissions == ["user"]


async def test_of_edits_made_at_the_same_time_one_is_stored(
    repository, account, monkeypatch
):
    all_have_read = asyncio.Barrier(3)
    execute = AsyncSession.execute

    async def read_all_then_write(self, statement, *args, **kwargs):
        if isinstance(statement, Update):
            await asyncio.wait_for(all_have_read.wait(), timeout=10)
        return await execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", read_all_then_write)
    results = await asyncio.gather(
        *(
            repository.replace_permissions(
                account.id, [key], username=_NAME, expected=account.permissions
            )
            for key in ("one", "two", "three")
        )
    )

    [winner] = [result for result in results if result is not None]
    assert await _stored(repository) == winner


async def test_a_deleted_account_is_returned_as_it_was_stored(repository, account):
    assert await repository.delete_account(account.id, username=_NAME) == account
    assert await _stored(repository) is None


async def test_an_id_of_another_account_deletes_nothing(repository, account):
    assert await repository.delete_account(account.id, username="listed") is None
    assert await _stored(repository) == account
