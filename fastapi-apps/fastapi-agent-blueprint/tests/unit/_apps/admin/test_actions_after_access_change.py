"""Page actions do nothing once the admin who opened the page has lost access."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui import background_tasks, ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.events import ClickEventArguments, handle_event  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src._apps.admin.pages import accounts, audit_log, change_password  # noqa: E402
from src._core.infrastructure.admin import auth as admin_auth  # noqa: E402
from src._core.infrastructure.admin.audit import AdminAction, AuditResult  # noqa: E402
from src.admin_identity.domain.dtos.admin_identity_dto import (  # noqa: E402
    AdminSessionDTO,
)
from src.docs.interface.admin.pages import docs_page  # noqa: E402
from tests.factories.admin_identity_factory import make_admin_identity_dto  # noqa: E402

_OWNER = AdminSessionDTO(user_id=1, username="owner")


class _Backend:
    """Every service the pages use. Records what an action asked for."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_available_permission_keys(self) -> list[str]:
        return ["accounts", "docs"]

    async def list_admin_accounts(self) -> list:
        return [make_admin_identity_dto(id=2, username="target")]

    async def get_account(self, admin_id: int, username: str):
        return make_admin_identity_dto(id=admin_id, username=username)

    async def list_filtered(self, _filter: Any, *, page: int, page_size: int):
        self.calls.append(f"list page {page}")
        return [], 120

    async def get_by_id(self, audit_id: int) -> None:
        self.calls.append("get_by_id")

    def __getattr__(self, name: str) -> Callable:
        async def call(*_args: Any, **_kwargs: Any) -> Any:
            self.calls.append(name)
            raise RuntimeError("recorded")

        return call


class _Screen:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.backend = _Backend()
        self.audited: list[dict[str, Any]] = []
        self.allowed = True
        self.pressed: ui.button | None = None
        self.enabled_during_check: list[bool] = []
        self._running: list[asyncio.Task] = []
        # Before the patch below: its own endless task must not be waited for.
        self.client = Client(Page("/_access_change_test"))

        async def gate(**_: Any) -> AdminSessionDTO | None:
            if self.pressed is not None:
                self.enabled_during_check.append(self.pressed.enabled)
            return _OWNER if self.allowed else None

        async def log(**kwargs: Any) -> None:
            self.audited.append(kwargs)

        async def quiet(*_: Any, **__: Any) -> None: ...

        logger = SimpleNamespace(log=log)
        monkeypatch.setattr(admin_auth, "require_auth", gate)
        monkeypatch.setattr(admin_auth, "require_auth_allowlisted", gate)
        monkeypatch.setattr(admin_auth, "get_audit_logger", lambda: logger)
        for page in (accounts, audit_log, change_password, docs_page):
            for name, value in {
                "require_auth": gate,
                "require_auth_allowlisted": gate,
                "admin_layout": lambda *a, **k: None,
                "get_audit_logger": lambda: logger,
                "get_audit_repository": lambda: self.backend,
                "get_admin_account_use_case": lambda: self.backend,
            }.items():
                if hasattr(page, name):
                    monkeypatch.setattr(page, name, value)
            monkeypatch.setattr(page.AdminErrorHandler, "handle", quiet)
        monkeypatch.setattr(
            docs_page.docs_admin_page, "_get_extra_service", lambda _: self.backend
        )
        # These clients have no socket, so the real one would never end.
        monkeypatch.setattr(Client, "connected", quiet)
        monkeypatch.setattr(ui, "notify", lambda *a, **k: None)
        monkeypatch.setattr(
            background_tasks,
            "create_or_defer",
            lambda task, **_: self._running.append(asyncio.create_task(task)),
        )

    async def open(self, page: Callable) -> None:
        with self.client:
            await page()
        self.backend.calls.clear()

    def fill(self, value: str) -> None:
        for element in list(self.client.elements.values()):
            # A date field refuses other text, and nothing is loaded then.
            if isinstance(element, (ui.input, ui.textarea)) and "(ISO)" not in str(
                element.props.get("label")
            ):
                element.set_value(value)

    async def press(self, label: str) -> None:
        """Click a button by its text or icon and wait for what it starts."""
        button = next(
            e
            for e in reversed(list(self.client.elements.values()))
            if isinstance(e, ui.button) and label in (e.text, e.props.get("icon"))
        )
        assert button.parent_slot is not None
        self.pressed = button
        self.enabled_during_check.clear()
        with button.parent_slot:
            for listener in list(button._event_listeners.values()):  # noqa: SLF001
                handle_event(
                    listener.handler,
                    ClickEventArguments(sender=button, client=self.client),
                )
        while self._running:
            await self._running.pop()


@pytest.fixture
async def screen(monkeypatch) -> _Screen:
    # Async, because NiceGUI's client needs a running loop.
    return _Screen(monkeypatch)


_ACTIONS = [
    (
        accounts.accounts_page,
        ["Create"],
        "create_account",
        (AdminAction.ACCOUNT_CREATE, "user", None),
    ),
    (
        accounts.accounts_page,
        ["edit", "Save"],
        "update_permissions",
        (AdminAction.PERMISSIONS_UPDATE, "user", "2"),
    ),
    (
        accounts.accounts_page,
        ["person_remove", "Remove"],
        "delete_account",
        (AdminAction.ACCOUNT_DELETE, "user", "2"),
    ),
    (
        change_password.change_password_page,
        ["Change Password"],
        "change_password",
        (AdminAction.PASSWORD_CHANGE, "auth", "1"),
    ),
    (audit_log.audit_log_page, ["Next"], "list page 2", None),
    (audit_log.audit_log_page, ["Apply"], "list page 1", None),
    (docs_page.docs_query_page, ["Ask"], "answer_question", None),
]


@pytest.mark.parametrize(
    ("page", "clicks", "call", "audit"), _ACTIONS, ids=[a[2] for a in _ACTIONS]
)
async def test_an_action_runs_only_while_the_access_lasts(
    screen, page, clicks, call, audit
):
    await screen.open(page)
    screen.fill("new@example.com")
    *before, last = clicks
    for label in before:
        await screen.press(label)

    await screen.press(last)
    assert screen.backend.calls == [call], "control: the action works with access"
    screen.backend.calls.clear()
    screen.audited.clear()

    screen.allowed = False
    await screen.press(last)

    assert screen.backend.calls == []
    refusals = [
        (e["action"], e["domain"], e["record_id"])
        for e in screen.audited
        if e["result"] == AuditResult.FAILURE
        and e["failure_reason"] == "PERMISSION_DENIED"
        and (e["admin_user_id"], e["admin_username"]) == (1, "owner")
    ]
    assert screen.enabled_during_check == [False], "locked before the check"
    assert refusals == ([audit] if audit else [])
    assert len(screen.audited) == len(refusals)


async def test_the_edit_dialog_opens_only_while_the_access_lasts(screen):
    await screen.open(accounts.accounts_page)

    screen.allowed = False
    await screen.press("edit")

    dialogs = [e for e in screen.client.elements.values() if isinstance(e, ui.dialog)]
    assert dialogs == []


async def test_an_audit_entry_opens_only_while_the_access_lasts(screen, monkeypatch):
    show: list[Callable] = []
    monkeypatch.setattr(
        audit_log, "_render_grid", lambda _rows, show_detail: show.append(show_detail)
    )
    await screen.open(audit_log.audit_log_page)

    with screen.client:
        await show[0](5)
        assert screen.backend.calls == ["get_by_id"]
        screen.allowed = False
        await show[0](5)

    assert screen.backend.calls == ["get_by_id"]
