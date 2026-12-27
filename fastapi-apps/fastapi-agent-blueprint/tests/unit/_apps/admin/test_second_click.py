"""A second click or Enter that is already on its way must not run the work again.

The events go through ``Client.handle_event``, the path the browser's messages
take, which is where NiceGUI drops those of a disabled element.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from nicegui import background_tasks, ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src._apps.admin.pages import login  # noqa: E402
from src._core.infrastructure.admin.layout import button_loading  # noqa: E402
from src.admin_identity.domain.exceptions.admin_identity_exceptions import (  # noqa: E402
    AdminInvalidCredentialsException,
)


@pytest.fixture
async def started(monkeypatch):
    """The tasks that events start, finished before the test ends."""
    tasks: list[asyncio.Task] = []
    create = background_tasks.create_or_defer

    def keep(coroutine, **kwargs):
        # NiceGUI also starts its own endless outbox loop through here.
        if coroutine.__name__ != "_await_and_handle_in_context":
            return create(coroutine, **kwargs)
        tasks.append(asyncio.create_task(coroutine))

    monkeypatch.setattr(background_tasks, "create_or_defer", keep)
    yield tasks
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _send(client: Client, element: ui.element, event: str) -> None:
    """What the browser sends for ``event``, without waiting for its handler."""
    [listener] = [
        item
        for item in element._event_listeners.values()  # noqa: SLF001
        if item.type.split(".")[0] == event
    ]
    client.handle_event({"id": element.id, "listener_id": listener.id, "args": []})
    await asyncio.sleep(0)


async def test_a_second_click_during_the_work_does_nothing(started):
    release = asyncio.Event()
    runs: list[int] = []

    async def work() -> None:
        async with button_loading(button):
            runs.append(1)
            await release.wait()

    with Client(Page("/_second_click_test")) as client:
        button = ui.button("Go", on_click=work)

    await _send(client, button, "click")
    await _send(client, button, "click")
    assert len(runs) == 1

    release.set()
    await asyncio.gather(*started)
    await _send(client, button, "click")
    await asyncio.gather(*started)
    assert len(runs) == 2, "the next click after the work runs it again"


class _SlowProvider:
    def __init__(self) -> None:
        self.attempts = 0
        self.release = asyncio.Event()

    async def authenticate(self, *_args, **_kwargs):
        self.attempts += 1
        await self.release.wait()
        raise AdminInvalidCredentialsException()


@pytest.mark.parametrize("second", ["click", "username", "password"])
async def test_one_sign_in_at_a_time(monkeypatch, started, second):
    provider = _SlowProvider()
    monkeypatch.setattr(login, "get_admin_auth_provider", lambda: provider)
    monkeypatch.setattr(login, "render_dark_mode_toggle", lambda: None)
    with Client(Page("/_login_test")) as client:
        login.login_page(SimpleNamespace(client=None))
    elements = list(client.elements.values())
    fields = {e.props.get("label"): e for e in elements if isinstance(e, ui.input)}
    [button] = [e for e in elements if isinstance(e, ui.button) and e.text == "Login"]

    await _send(client, fields["Password"], "keydown")
    if second == "click":
        await _send(client, button, "click")
    else:
        await _send(client, fields[second.title()], "keydown")

    assert provider.attempts == 1
    provider.release.set()
    await asyncio.gather(*started)
    assert button.enabled
