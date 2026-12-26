"""One stored value this version does not know must not blank the audit log (#448).

The read side shows such a row as stored; the write side stays strict.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import delete

from src._core.infrastructure.admin.audit import (
    AdminAction,
    AdminAuditLogRepository,
    AuditLogDTO,
    AuditLogFilter,
    AuditResult,
)
from src._core.infrastructure.admin.audit.models.audit_log_model import AdminAuditLog

_DOMAIN = "unknown-value-test"


@pytest.fixture
async def repo_with_rows(test_db):
    """One row this version can read and one a newer (or older) version wrote."""
    known = AdminAuditLog(
        admin_username="alice",
        action="LOGIN",
        domain=_DOMAIN,
        result="SUCCESS",
    )
    unknown = AdminAuditLog(
        admin_username="bob",
        action="UPDATE",
        domain=_DOMAIN,
        result="DENIED",
        after_state={"a": 1},
    )
    async with test_db.session() as session:
        session.add_all([known, unknown])
        await session.commit()
        ids = {"known": known.id, "unknown": unknown.id}
    yield AdminAuditLogRepository(test_db), ids
    async with test_db.session() as session:
        await session.execute(
            delete(AdminAuditLog).where(AdminAuditLog.domain == _DOMAIN)
        )
        await session.commit()


@pytest.mark.asyncio
async def test_list_keeps_every_row_and_the_stored_text(repo_with_rows):
    repo, ids = repo_with_rows

    rows, total = await repo.list_filtered(AuditLogFilter(domains=(_DOMAIN,)))

    assert total == 2
    by_id = {row.id: row for row in rows}
    assert by_id[ids["known"]].action is AdminAction.LOGIN
    assert by_id[ids["known"]].result is AuditResult.SUCCESS
    assert by_id[ids["unknown"]].action == "UPDATE"
    assert by_id[ids["unknown"]].result == "DENIED"


@pytest.mark.asyncio
async def test_detail_keeps_the_stored_text(repo_with_rows):
    repo, ids = repo_with_rows

    record = await repo.get_by_id(ids["unknown"])

    assert record is not None
    assert (record.action, record.result) == ("UPDATE", "DENIED")
    assert record.after_state == {"a": 1}
    known = await repo.get_by_id(ids["known"])
    assert known is not None and known.action is AdminAction.LOGIN


@pytest.mark.parametrize(
    ("field", "value"), [("action", "UPDATE"), ("result", "DENIED")]
)
def test_the_write_side_still_refuses_an_unknown_value(field, value):
    values = {
        "admin_username": "alice",
        "action": AdminAction.LOGIN,
        "domain": _DOMAIN,
        "result": AuditResult.SUCCESS,
        field: value,
    }
    with pytest.raises(ValidationError):
        AuditLogDTO(**values)
