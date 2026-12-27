"""The admin screens say why a search term is refused and run no search (#511).

The values against the database: ``tests/integration/.../test_search_term_values.py``.
"""

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src._core.infrastructure.admin import base_admin_page as module  # noqa: E402
from src._core.infrastructure.admin.base_admin_page import (  # noqa: E402
    BaseAdminPage,
    ColumnConfig,
)

_REFUSED = {
    "too long": "a" * 256,
    "far too long": "a" * 50_000,
    "nul": "ki\x00m",
    "high surrogate": "\ud800",
    "low surrogate": "kim\udfff",
}


async def _connected(*_args, **_kwargs) -> None:
    """These clients have no socket, so ``client.connected()`` would never end."""


def _page() -> BaseAdminPage:
    return BaseAdminPage(
        domain_name="test",
        display_name="Test",
        columns=[ColumnConfig(field_name="name", header_name="Name")],
        searchable_fields=["name"],
        log_reads=False,
    )


@pytest.mark.parametrize("term", _REFUSED.values(), ids=_REFUSED)
async def test_the_list_shows_why_and_no_records(monkeypatch, term):
    """Not the unfiltered list: that would read as what the search found."""
    page = _page()
    fetched: list = []

    async def fetch(*args):
        fetched.append(args)

    monkeypatch.setattr(page, "_fetch_list_data", fetch)
    monkeypatch.setattr(Client, "connected", _connected)
    with Client(Page("/_search_term_test")) as client:
        await page.render_list(search=term)

    assert fetched == []
    elements = list(client.elements.values())
    assert [e.value for e in elements if isinstance(e, ui.input)] == [""]
    assert any(
        e.text.startswith("Search term ") for e in elements if isinstance(e, ui.label)
    )
    assert not [e for e in elements if isinstance(e, ui.aggrid)]


@pytest.mark.parametrize("term", _REFUSED.values(), ids=_REFUSED)
def test_enter_on_a_refused_term_stays_and_says_why(monkeypatch, term):
    visited: list[str] = []
    monkeypatch.setattr(module, "navigate_to", visited.append)
    with Client(Page("/_search_term_test")) as client:
        _page().render_search_bar("")
    [box] = [e for e in client.elements.values() if isinstance(e, ui.input)]
    box.set_value(term)
    [enter] = [
        listener
        for listener in box._event_listeners.values()  # noqa: SLF001
        if listener.type.startswith("keyup")
    ]

    assert enter.handler is not None
    enter.handler()

    assert visited == []
    assert box.error is not None and box.error.startswith("Search term ")
    box.set_value("kim")
    assert box.error is None


@pytest.mark.parametrize("view", ["list", "detail"])
@pytest.mark.parametrize("fails", [False, True])
async def test_a_load_ending_after_the_page_is_gone_draws_nothing(
    monkeypatch, view, fails
):
    page = _page()
    notices: list = []

    async def fetch(*_args):
        ui.context.client.delete()
        if fails:
            raise RuntimeError("database down")
        return None, None

    monkeypatch.setattr(page, f"_fetch_{view}_data", fetch)
    monkeypatch.setattr(Client, "connected", _connected)
    monkeypatch.setattr(ui, "notify", lambda message, **_: notices.append(message))
    drawn: list = []
    for hook in ("render_list_header", "render_detail_header", "_render_back_button"):
        monkeypatch.setattr(page, hook, lambda *a: drawn.append(a))
    with Client(Page("/_search_term_test")):
        await (page.render_list() if view == "list" else page.render_detail(1))

    assert (notices, drawn) == ([], [])
