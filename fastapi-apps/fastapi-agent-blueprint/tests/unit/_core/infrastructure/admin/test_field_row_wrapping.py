"""``c.field_row`` values wrap instead of widening the page (#448 D8).

A long unbroken value (a source URL, an external prompt ref) has a min-content
width as long as the string, so the detail card overflowed the viewport.
``overflow-wrap: anywhere`` shrinks that minimum while ordinary text still breaks
at spaces.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._core.infrastructure.admin import components as c  # noqa: E402


@pytest.fixture(autouse=True)
def _ui_slot():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_field_row_test")):
        yield


@pytest.mark.parametrize("is_empty", [False, True])
def test_value_label_can_break_inside_an_unbroken_string(is_empty):
    row = c.field_row("Source", "https://example.com/" + "x" * 300, is_empty=is_empty)

    value = [e for e in row.default_slot.children if isinstance(e, ui.label)][-1]

    assert "wrap-anywhere" in value.classes
