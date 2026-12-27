"""One unusable ``permissions`` value must not take the other accounts with it (#516)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, insert, text

from src.admin_identity.domain.dtos.admin_identity_dto import AdminIdentityDTO
from src.admin_identity.domain.services.admin_identity_service import (
    AdminIdentityService,
)
from src.admin_identity.infrastructure.database.models.admin_identity_model import (
    AdminIdentityModel,
)
from src.admin_identity.infrastructure.repositories.admin_identity_repository import (
    AdminIdentityRepository,
)

_GOOD, _BAD = "perm_good", "perm_bad"

# What a manual fix or an import can leave behind. "accounts" is in most of them:
# a value that cannot be read must not count as holding it.
_MALFORMED = [{"accounts": True}, "accounts", 5, [1], ["accounts", 1]]

# Text that is not JSON at all. Only SQLite stores it; the others refuse the write.
_NOT_JSON = ["docs", "['accounts']", "accounts,docs", "", "[" * 200_000]


@pytest.fixture
def repository(test_db) -> AdminIdentityRepository:
    return AdminIdentityRepository(database=test_db)


@pytest.fixture(
    params=[(value, False) for value in _MALFORMED]
    + [(value, True) for value in _NOT_JSON],
    ids=lambda param: f"{'text' if param[1] else 'json'}-{param[0]!r:.20}",
)
async def stored(request, test_db) -> AsyncIterator[None]:
    """A normal account and one with the malformed value."""
    value, is_raw_text = request.param
    if is_raw_text and test_db.async_engine.dialect.name != "sqlite":
        pytest.skip("this database refuses text that is not JSON")
    async with test_db.session() as session:
        # A statement, not the repository: the app never writes such a value.
        await session.execute(
            insert(AdminIdentityModel),
            [
                {
                    "username": username,
                    "full_name": username,
                    "email": f"{username}@example.com",
                    "password": "x",
                    "permissions": permissions,
                }
                for username, permissions in (
                    (_GOOD, ["accounts", "docs"]),
                    (_BAD, [] if is_raw_text else value),
                )
            ],
        )
        if is_raw_text:
            await session.execute(
                text(
                    "UPDATE admin_identity SET permissions = :raw WHERE username = :u"
                ),
                {"raw": value, "u": _BAD},
            )
        await session.commit()
    yield
    async with test_db.session() as session:
        await session.execute(
            delete(AdminIdentityModel).where(
                AdminIdentityModel.username.in_([_GOOD, _BAD])
            )
        )
        await session.commit()


async def _listed(repository: AdminIdentityRepository) -> dict[str, AdminIdentityDTO]:
    return {row.username: row for row in await repository.select_all_admins()}


@pytest.mark.usefixtures("stored")
async def test_the_other_accounts_are_listed_and_the_bad_one_is_marked(repository):
    rows = await _listed(repository)

    assert rows[_GOOD].permissions == ["accounts", "docs"]
    assert rows[_GOOD].permissions_malformed is False
    assert rows[_BAD].permissions == []
    assert rows[_BAD].permissions_malformed is True


@pytest.mark.usefixtures("stored")
async def test_every_way_to_read_the_bad_account_works(repository):
    listed = (await _listed(repository))[_BAD]

    by_id = await repository.select_data_by_id(listed.id)
    by_name = await repository.select_data_by_username(_BAD)

    assert by_id == by_name == listed


@pytest.mark.usefixtures("stored")
async def test_only_readable_permissions_count_as_holding_accounts(repository):
    rows = await _listed(repository)
    others = [row for name, row in rows.items() if name not in (_GOOD, _BAD)]

    remaining = await repository.count_accounts_permission_holders(
        exclude_admin_id=rows[_GOOD].id
    )

    assert remaining == sum("accounts" in row.permissions for row in others)


@pytest.mark.usefixtures("stored")
@pytest.mark.parametrize("saved", [["docs"], []])
async def test_saving_permissions_repairs_the_account(repository, saved):
    service = AdminIdentityService(admin_repository=repository)
    broken = (await _listed(repository))[_BAD]

    await service.update_admin_permissions(broken.id, saved)

    repaired = (await _listed(repository))[_BAD]
    assert repaired.permissions == saved
    assert repaired.permissions_malformed is False
