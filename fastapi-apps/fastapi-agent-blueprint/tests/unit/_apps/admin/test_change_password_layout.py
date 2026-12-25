"""The change-password card fits a phone screen (#448 D9).

The card had a fixed ``w-96`` (24rem) width, wider than the content area of a
390px viewport, so the page scrolled sideways. ``max-w-full`` lets it shrink
while keeping the 24rem width wherever there is room.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._apps.admin.pages import change_password  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.parametrize("forced", [True, False])
async def test_card_never_grows_wider_than_its_container(monkeypatch, forced):
    from nicegui.client import Client
    from nicegui.page import page as Page

    async def session():
        return SimpleNamespace(password_temporary=forced)

    monkeypatch.setattr(change_password, "require_auth_allowlisted", session)
    monkeypatch.setattr(change_password, "admin_layout", lambda *a, **kw: None)

    with Client(Page("/_change_password_layout_test")) as client:
        await change_password.change_password_page()
        (card,) = [e for e in client.elements.values() if isinstance(e, ui.card)]

    assert "w-96" in card.classes
    assert "max-w-full" in card.classes
