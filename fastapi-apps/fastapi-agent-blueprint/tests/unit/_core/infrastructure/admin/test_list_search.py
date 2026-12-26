"""The list search box and the pagination links that keep its term (#448)."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from nicegui import events, helpers

from src._core.application.dtos.base_response import PaginationInfo
from src._core.infrastructure.admin import base_admin_page as module
from src._core.infrastructure.admin.base_admin_page import BaseAdminPage, ColumnConfig

# Every one of these changes meaning when pasted into a query string as it is.
_TERMS = ["kim", "a&b", "c#", "a+b", "100%", "%41", "Jane Doe", "홍길동", "x=1?y"]


class _FakeInput:
    def __init__(self, value: str | None) -> None:
        self.value = value
        self.handlers: dict[str, Any] = {}

    def on(self, event: str, handler: Any) -> "_FakeInput":
        self.handlers[event] = handler
        return self

    def classes(self, *_: str) -> "_FakeInput":
        return self


def _page() -> BaseAdminPage:
    return BaseAdminPage(
        domain_name="test",
        display_name="Test",
        columns=[ColumnConfig(field_name="name", header_name="Name")],
        searchable_fields=["name"],
    )


def _press_enter(monkeypatch: pytest.MonkeyPatch, typed: str | None) -> str:
    box = _FakeInput(typed)
    visited: list[str] = []
    monkeypatch.setattr(module.c, "text_field", lambda *a, **k: box)
    monkeypatch.setattr(module, "navigate_to", visited.append)
    _page().render_search_bar("")

    # keyup: at keydown an IME may not have committed the last syllable yet.
    handler = box.handlers["keyup.enter"]
    # What the browser sends for a key press: no `value` on the event.
    event = events.GenericEventArguments(sender=None, client=None, args={})  # type: ignore[arg-type]
    if helpers.expects_arguments(handler):
        handler(event)
    else:
        handler()
    (url,) = visited
    return url


def _page_urls(monkeypatch: pytest.MonkeyPatch, search: str) -> list[str]:
    captured: dict[str, Any] = {}
    visited: list[str] = []
    monkeypatch.setattr(module.c, "pagination", lambda **k: captured.update(k))
    monkeypatch.setattr(module, "navigate_to", visited.append)
    pagination = PaginationInfo(
        current_page=2,
        page_size=20,
        total_items=60,
        total_pages=3,
        has_previous=True,
        has_next=True,
        next_page=3,
        previous_page=1,
    )
    _page().render_pagination(pagination, search)
    captured["on_prev"]()
    captured["on_next"]()
    return visited


def _query(url: str) -> dict[str, list[str]]:
    assert urlsplit(url).fragment == ""
    return parse_qs(urlsplit(url).query)


@pytest.mark.parametrize("term", _TERMS)
def test_enter_searches_for_the_typed_term(monkeypatch, term):
    url = _press_enter(monkeypatch, f"  {term} ")

    assert urlsplit(url).path == "/admin/test"
    assert _query(url) == {"search": [term]}


@pytest.mark.parametrize("typed", [None, "", "   "])
def test_enter_on_an_empty_box_opens_the_unfiltered_list(monkeypatch, typed):
    assert _press_enter(monkeypatch, typed) == "/admin/test"


@pytest.mark.parametrize("term", _TERMS)
def test_pagination_keeps_the_term(monkeypatch, term):
    previous, following = _page_urls(monkeypatch, term)

    assert _query(previous) == {"page": ["1"], "search": [term]}
    assert _query(following) == {"page": ["3"], "search": [term]}


def test_pagination_without_a_term_adds_none(monkeypatch):
    assert _page_urls(monkeypatch, "") == [
        "/admin/test?page=1",
        "/admin/test?page=3",
    ]
