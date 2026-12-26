"""/admin/accounts: permission names and where the create form sits (#448)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from nicegui import background_tasks, ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.events import ClickEventArguments, handle_event  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src._apps.admin.pages import accounts  # noqa: E402
from src.admin_identity.domain.dtos.admin_identity_dto import (  # noqa: E402
    AdminIdentityDTO,
)

_KEYS = ["accounts", "agents", "ai_usage", "audit_log", "old_key", "prompts"]


class _UseCase:
    def get_available_permission_keys(self) -> list[str]:
        return _KEYS

    async def list_admin_accounts(self) -> list[AdminIdentityDTO]:
        return [
            AdminIdentityDTO(
                id=1,
                username="ops",
                full_name="Ops",
                email="ops@example.com",
                password="x",
                created_at=datetime(2026, 1, 1),
                updated_at=datetime(2026, 1, 1),
                permissions=["ai_usage", "audit_log", "gone_key"],
            )
        ]


@pytest.fixture
async def rendered(monkeypatch):
    async def session(**_kwargs):
        return SimpleNamespace(user_id=1, username="ops")

    monkeypatch.setattr(accounts, "require_auth", session)
    monkeypatch.setattr(accounts, "get_admin_account_use_case", _UseCase)
    monkeypatch.setattr(accounts, "admin_layout", lambda *a, **k: None)
    monkeypatch.setattr(
        accounts,
        "page_configs",
        [SimpleNamespace(domain_name="ai_usage", display_name="AI Usage")],
    )
    with Client(Page("/_accounts_test")) as client:
        await accounts.accounts_page()
    # Returned outside the slot: an async fixture's teardown runs in another
    # task, where NiceGUI's slot stack is empty.
    return list(client.elements.values())


async def test_permissions_read_as_names_and_unknown_keys_as_stored(rendered):
    texts = [e.text for e in rendered if isinstance(e, ui.label)]
    boxes = [e.text for e in rendered if isinstance(e, ui.checkbox)]

    assert "Permissions: AI Usage, Audit Log, gone_key" in texts
    assert boxes == [
        "Accounts",
        "Agents",
        "AI Usage",
        "Audit Log",
        "old_key",
        "Prompts",
    ]


async def test_create_form_comes_before_the_account_list(rendered):
    form = next(i for i, e in enumerate(rendered) if isinstance(e, ui.expansion))
    card = next(i for i, e in enumerate(rendered) if isinstance(e, ui.card))
    children = rendered[form].parent_slot.children

    holder = rendered[card].parent_slot.parent
    assert children.index(rendered[form]) < children.index(holder)
    assert rendered[form].value is False  # collapsed, so the list stays in reach


async def test_create_still_saves_the_permission_keys(rendered, monkeypatch):
    saved: list[list[str]] = []

    async def create(_self, dto):
        saved.append(dto.permissions)
        raise RuntimeError("stop after capturing")

    async def quiet(*_args, **_kwargs):
        return None

    monkeypatch.setattr(_UseCase, "create_account", create, raising=False)
    monkeypatch.setattr(
        accounts, "get_audit_logger", lambda: SimpleNamespace(log=quiet)
    )
    monkeypatch.setattr(accounts.AdminErrorHandler, "handle", quiet)
    for field in (e for e in rendered if isinstance(e, ui.input)):
        field.set_value("new@example.com")
    button = next(
        e for e in rendered if isinstance(e, ui.button) and e.text == "Create"
    )
    await _click(button, monkeypatch)

    assert saved == [_KEYS]


async def test_permission_audit_records_what_was_saved(rendered, monkeypatch):
    """The use case may save more than the dialog sent (keys it cannot draw)."""
    logged: list[dict] = []

    async def update(_self, **_kwargs):
        return SimpleNamespace(permissions=["ai_usage", "audit_log", "gone_key"])

    async def log(**kwargs):
        logged.append(kwargs)

    async def quiet(*_args, **_kwargs):
        return None

    monkeypatch.setattr(_UseCase, "update_permissions", update, raising=False)
    monkeypatch.setattr(accounts, "get_audit_logger", lambda: SimpleNamespace(log=log))
    # The success path redraws the list and toasts; neither is under test.
    monkeypatch.setattr(accounts, "_render_admin_list", lambda *a, **k: None)
    monkeypatch.setattr(accounts.ui, "notify", lambda *a, **k: None)
    edit = next(
        e
        for e in rendered
        if isinstance(e, ui.button) and e.props.get("icon") == "edit"
    )
    client = edit.client
    before = set(client.elements)
    await _click(edit, monkeypatch)
    save = next(
        e
        for key, e in client.elements.items()
        if key not in before and isinstance(e, ui.button) and e.text == "Save"
    )
    await _click(save, monkeypatch)

    [entry] = logged
    assert entry["before_state"] == {
        "permissions": ["ai_usage", "audit_log", "gone_key"]
    }
    assert entry["after_state"] == {
        "permissions": ["ai_usage", "audit_log", "gone_key"]
    }


async def _click(button, monkeypatch) -> None:
    pending: list = []
    monkeypatch.setattr(
        background_tasks, "create_or_defer", lambda task, **_: pending.append(task)
    )
    with button.parent_slot:
        for listener in button._event_listeners.values():  # noqa: SLF001
            handle_event(
                listener.handler,
                ClickEventArguments(sender=button, client=button.client),
            )
    for task in pending:
        await task
