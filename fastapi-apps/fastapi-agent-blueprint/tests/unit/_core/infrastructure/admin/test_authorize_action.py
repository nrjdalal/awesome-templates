"""authorize_action: the page's own check, made again when the page is used."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src._core.infrastructure.admin import auth as admin_auth
from src._core.infrastructure.admin.audit import AdminAction, AuditResult
from src.admin_identity.domain.dtos.admin_identity_dto import AdminSessionDTO
from src.admin_identity.domain.exceptions.admin_identity_exceptions import (
    AdminInvalidTokenException,
)

_OWNER = AdminSessionDTO(
    user_id=1, username="owner", permissions=["accounts"], credential="c1"
)


class _Accounts:
    """The stored accounts, by ID."""

    def __init__(self) -> None:
        self.by_id = {1: _OWNER}

    async def admin_login(self, request: Any) -> AdminSessionDTO:
        raise NotImplementedError

    async def get_admin_session(self, admin_id: int) -> AdminSessionDTO:
        if admin_id not in self.by_id:
            raise AdminInvalidTokenException()
        return self.by_id[admin_id]


@pytest.fixture
def browser(monkeypatch):
    """A browser signed in as the owner, and what the check did with it."""
    accounts = _Accounts()
    seen = SimpleNamespace(storage={}, accounts=accounts, went_to=[], audited=[])

    async def log(**kwargs: Any) -> None:
        seen.audited.append(kwargs)

    monkeypatch.setattr(
        admin_auth,
        "app",
        SimpleNamespace(storage=SimpleNamespace(user=seen.storage)),
    )
    monkeypatch.setattr(admin_auth, "navigate_to", seen.went_to.append)
    monkeypatch.setattr(
        admin_auth, "get_audit_logger", lambda: SimpleNamespace(log=log)
    )
    monkeypatch.setattr(
        admin_auth,
        "_admin_auth_provider",
        admin_auth.AdminAuthProvider(lambda: accounts),
    )
    admin_auth.AdminAuthProvider.login(_OWNER)
    return seen


def _change(browser, what: str) -> None:
    accounts = browser.accounts.by_id
    if what == "permission removed":
        accounts[1] = _OWNER.model_copy(update={"permissions": ["docs"]})
    elif what == "password change required":
        accounts[1] = _OWNER.model_copy(update={"password_temporary": True})
    elif what == "credential changed":
        accounts[1] = _OWNER.model_copy(update={"credential": "c2"})
    elif what == "account deleted":
        del accounts[1]
    elif what == "signed out":
        admin_auth.AdminAuthProvider.logout()
    elif what == "someone else signed in":
        accounts[2] = _OWNER.model_copy(update={"user_id": 2, "username": "other"})
        admin_auth.AdminAuthProvider.login(accounts[2])


@pytest.mark.parametrize("page_key", ["accounts", None])
async def test_an_unchanged_session_passes_and_leaves_no_trace(browser, page_key):
    session = await admin_auth.authorize_action(
        _OWNER, page_key=page_key, audit=AdminAction.ACCOUNT_DELETE
    )

    assert session == _OWNER
    assert browser.went_to == [] and browser.audited == []


@pytest.mark.parametrize(
    ("change", "target"),
    [
        ("permission removed", "/admin/"),
        ("password change required", "/admin/change-password"),
        ("credential changed", "/admin/login"),
        ("account deleted", "/admin/login"),
        ("signed out", "/admin/login"),
        ("someone else signed in", "/admin/"),
    ],
)
async def test_a_refusal_sends_the_browser_away_and_names_the_page_owner(
    browser, change, target
):
    _change(browser, change)

    session = await admin_auth.authorize_action(
        _OWNER,
        page_key="accounts",
        audit=AdminAction.ACCOUNT_DELETE,
        audit_domain="user",
        record_id="9",
    )

    assert session is None
    assert browser.went_to == [target]
    assert browser.audited == [
        {
            "action": AdminAction.ACCOUNT_DELETE,
            "domain": "user",
            "record_id": "9",
            "result": AuditResult.FAILURE,
            "failure_reason": "PERMISSION_DENIED",
            "admin_user_id": 1,
            "admin_username": "owner",
        }
    ]


@pytest.mark.parametrize(
    ("change", "allowed"),
    [
        ("permission removed", True),
        ("password change required", True),
        ("account deleted", False),
        ("signed out", False),
        ("someone else signed in", False),
    ],
)
async def test_a_page_without_a_key_needs_only_the_same_signed_in_admin(
    browser, change, allowed
):
    _change(browser, change)

    session = await admin_auth.authorize_action(_OWNER, page_key=None)

    assert (session is not None) is allowed
    assert browser.audited == [], "nothing was asked to be audited"
