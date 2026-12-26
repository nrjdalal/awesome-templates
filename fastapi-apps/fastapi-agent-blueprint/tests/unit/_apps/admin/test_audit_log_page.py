"""/admin/audit-log: pagination and filter row (#448), what a load changes (#480)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from nicegui import background_tasks, ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.events import ClickEventArguments, handle_event  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src._apps.admin.pages import audit_log  # noqa: E402
from src._core.infrastructure.admin.audit import AuditLogSummaryDTO  # noqa: E402
from src._core.infrastructure.admin.theme import AdminClasses  # noqa: E402


class _Repository:
    def __init__(self, total: int) -> None:
        self.total = total

    async def list_filtered(self, _filter, *, page: int, page_size: int):
        return [], self.total


async def _open(monkeypatch, total: int) -> list:
    async def session(**_kwargs):
        return SimpleNamespace(user_id=1, username="ops")

    monkeypatch.setattr(audit_log, "require_auth", session)
    monkeypatch.setattr(audit_log, "admin_layout", lambda *a, **k: None)
    monkeypatch.setattr(audit_log, "get_audit_repository", lambda: _Repository(total))
    with Client(Page("/_audit_log_test")) as client:
        await audit_log.audit_log_page()
    return list(client.elements.values())


@pytest.mark.parametrize(
    ("total", "label", "disabled"),
    [
        (0, "1 / 1", [True, True]),
        (6, "1 / 1", [True, True]),
        (120, "1 / 3", [True, False]),
    ],
)
async def test_pagination_is_the_shared_one_and_always_there(
    monkeypatch, total, label, disabled
):
    elements = await _open(monkeypatch, total)

    [bar] = [e for e in elements if AdminClasses.PAGINATION in e.classes]
    prev_button, page_label, next_button = list(bar)
    assert [prev_button.text, next_button.text] == ["Previous", "Next"]
    assert page_label.text == label
    assert [b.props.get("disable") is not None for b in (prev_button, next_button)] == (
        disabled
    )
    assert f"Total: {total}" in [e.text for e in elements if isinstance(e, ui.label)]


async def test_since_and_until_wrap_together(monkeypatch):
    elements = await _open(monkeypatch, 0)
    fields = {e.props.get("label"): e for e in elements if isinstance(e, ui.input)}

    slot = fields["Since (ISO)"].parent_slot
    assert slot is not None
    assert list(slot.parent) == [fields["Since (ISO)"], fields["Until (ISO)"]]


@pytest.mark.parametrize("label", ["Since (ISO)", "Until (ISO)"])
async def test_a_date_field_is_wide_enough_for_a_timestamp(monkeypatch, label):
    elements = await _open(monkeypatch, 0)
    [field] = [e for e in elements if e.props.get("label") == label]

    # 20rem holds 2026-12-31T23:59:59.999999+09:00. The cap is on the viewport
    # because both rows around the field size to their content, so a percentage of
    # them caps nothing. CI has no browser to measure either.
    assert {"w-80", "max-w-[calc(100vw-2rem)]"} <= set(field.classes)


class _Recorder:
    """150 rows, three pages; remembers each load and can hold or fail it.

    The one row it returns says which filter and page it answers.
    """

    def __init__(self) -> None:
        self.loads: list[tuple[str | None, int]] = []
        self.gate = asyncio.Event()
        self.gate.set()
        self.fail = False

    async def list_filtered(self, filter_vo, *, page: int, page_size: int):
        self.loads.append((filter_vo.username_like, page))
        await self.gate.wait()
        if self.fail:
            raise RuntimeError("audit store down")
        row = AuditLogSummaryDTO(
            id=1,
            admin_username="ops",
            action="LOGIN",
            domain="auth",
            record_id=f"{filter_vo.username_like}:{page}",
            result="SUCCESS",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        return [row], 150


class _Screen:
    """The open page: clicks its buttons and reads what it shows."""

    def __init__(self, client: Client, running: list) -> None:
        self.client = client
        self.running: list = running

    def _all(self, kind) -> list:
        return [e for e in self.client.elements.values() if isinstance(e, kind)]

    def button(self, text: str) -> ui.button:
        # Pagination is redrawn after every load, so look the button up each time.
        return next(e for e in reversed(self._all(ui.button)) if e.text == text)

    def type_username(self, value: str) -> None:
        next(
            e for e in self._all(ui.input) if e.props["label"] == "Username contains"
        ).set_value(value)

    async def click(self, text: str) -> None:
        """Send the click without waiting for what it starts."""
        button = self.button(text)
        slot = button.parent_slot
        assert slot is not None
        with slot:
            for listener in button._event_listeners.values():  # noqa: SLF001
                handle_event(
                    listener.handler,
                    ClickEventArguments(sender=button, client=self.client),
                )
        await asyncio.sleep(0)

    async def settle(self) -> None:
        await asyncio.gather(*self.running)

    async def press(self, text: str) -> None:
        await self.click(text)
        await self.settle()

    def shown(self) -> tuple[list[str], list[str]]:
        """``([total, pager label], record column of the table)``."""
        labels = [
            e.text
            for e in self._all(ui.label)
            if e.text.startswith("Total:") or " / " in e.text
        ]
        rows = [
            row["record_id"]
            for grid in self._all(ui.aggrid)
            for row in grid.options["rowData"]
        ]
        return labels, rows


def _serve(monkeypatch, repository: _Recorder) -> None:
    async def session(**_kwargs):
        return SimpleNamespace(user_id=1, username="ops")

    monkeypatch.setattr(audit_log, "require_auth", session)
    monkeypatch.setattr(audit_log, "admin_layout", lambda *a, **k: None)
    monkeypatch.setattr(audit_log, "get_audit_repository", lambda: repository)


async def _open_screen(monkeypatch, repository: _Recorder) -> tuple[_Screen, list]:
    """Returns the screen and the list that collects its notifications."""
    _serve(monkeypatch, repository)
    notices: list = []
    monkeypatch.setattr(ui, "notify", lambda message, **_: notices.append(message))
    with Client(Page("/_audit_log_screen_test")) as client:
        await audit_log.audit_log_page()
    running: list = []
    monkeypatch.setattr(
        background_tasks,
        "create_or_defer",
        lambda task, **_: running.append(asyncio.create_task(task)),
    )
    return _Screen(client, running), notices


async def test_paging_keeps_the_applied_filter(monkeypatch):
    repository = _Recorder()
    screen, _ = await _open_screen(monkeypatch, repository)

    screen.type_username("other")  # typed, not applied
    await screen.press("Next")
    await screen.press("Apply")
    screen.type_username("someone else")  # typed over, not applied
    await screen.press("Next")
    await screen.press("Previous")

    assert repository.loads == [
        (None, 1),
        (None, 2),
        ("other", 1),
        ("other", 2),
        ("other", 1),
    ]


async def test_clicks_during_a_slow_load_start_nothing(monkeypatch):
    repository = _Recorder()
    screen, _ = await _open_screen(monkeypatch, repository)
    await screen.press("Next")  # page 2 of 3: both pager buttons are enabled
    before = screen.shown()

    repository.gate.clear()
    await screen.click("Next")
    for text in ("Previous", "Next", "Apply"):
        assert "disable" in screen.button(text).props, text
    # Clicks sent before the browser learned that the buttons are disabled.
    screen.type_username("other")
    for text in ("Next", "Previous", "Apply"):
        await screen.click(text)

    assert repository.loads == [(None, 1), (None, 2), (None, 3)]
    assert screen.shown() == before, "nothing changes until the load answers"

    repository.gate.set()
    await screen.settle()

    assert screen.shown() == (["Total: 150", "3 / 3"], ["None:3"])
    assert "disable" not in screen.button("Previous").props
    assert "disable" not in screen.button("Apply").props


@pytest.mark.parametrize("failing", ["Next", "Previous", "Apply"])
async def test_a_failed_load_changes_nothing_and_says_so(monkeypatch, failing):
    repository = _Recorder()
    screen, notices = await _open_screen(monkeypatch, repository)
    await screen.press("Next")
    before = screen.shown()
    assert before == (["Total: 150", "2 / 3"], ["None:2"])

    screen.type_username("other")
    repository.fail = True
    await screen.press(failing)

    assert screen.shown() == before
    assert len(notices) == 1
    for text in ("Previous", "Next", "Apply"):
        assert "disable" not in screen.button(text).props, text

    # The next move starts from what is on screen, with the filter that drew it.
    repository.fail = False
    repository.loads.clear()
    await screen.press("Next")

    assert repository.loads == [(None, 3)]
    assert screen.shown() == (["Total: 150", "3 / 3"], ["None:3"])


async def test_the_page_stays_usable_when_the_first_load_fails(monkeypatch):
    repository = _Recorder()
    repository.fail = True
    screen, notices = await _open_screen(monkeypatch, repository)

    assert len(notices) == 1
    assert screen.shown() == (["1 / 1"], [])

    repository.fail = False
    await screen.press("Apply")

    assert screen.shown() == (["Total: 150", "1 / 3"], ["None:1"])


async def test_a_cancelled_load_draws_nothing_and_frees_the_page(monkeypatch):
    repository = _Recorder()
    screen, _ = await _open_screen(monkeypatch, repository)

    repository.gate.clear()
    await screen.click("Next")
    drawn = set(screen.client.elements)
    cancelled = screen.running.pop()
    cancelled.cancel()
    await asyncio.gather(cancelled, return_exceptions=True)

    assert set(screen.client.elements) == drawn

    repository.gate.set()
    repository.loads.clear()
    await screen.press("Apply")

    assert repository.loads == [(None, 1)]
    assert screen.shown() == (["Total: 150", "1 / 3"], ["None:1"])


async def test_a_first_load_cut_off_by_the_page_timeout_draws_nothing(monkeypatch):
    # NiceGUI cancels a page that is not built in time and deletes its client;
    # anything drawn after that is logged as an error.
    repository = _Recorder()
    repository.gate.clear()
    _serve(monkeypatch, repository)
    client = Client(Page("/_audit_log_timeout_test"))

    async def open_page() -> None:
        with client:
            await audit_log.audit_log_page()

    opening = asyncio.create_task(open_page())
    while not repository.loads:
        await asyncio.sleep(0)
    drawn = set(client.elements)
    opening.cancel()
    await asyncio.gather(opening, return_exceptions=True)

    assert set(client.elements) == drawn
    client.delete()


async def test_a_row_sends_only_what_the_table_uses(monkeypatch):
    screen, _ = await _open_screen(monkeypatch, _Recorder())

    [grid] = [e for e in screen.client.elements.values() if isinstance(e, ui.aggrid)]
    [row] = grid.options["rowData"]
    columns = {column["field"] for column in grid.options["columnDefs"]}

    # Not admin_user_id or correlation_id: no column shows them. ``id`` opens the
    # detail, which reads the record again on the server.
    assert set(row) == columns | {"id"}
