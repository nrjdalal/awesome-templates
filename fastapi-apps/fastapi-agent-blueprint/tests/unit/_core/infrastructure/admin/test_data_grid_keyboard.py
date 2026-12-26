"""``c.data_grid``: what opens on a click also opens with Enter (#480)."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("nicegui")

from src._core.infrastructure.admin import components as c  # noqa: E402

_COLUMNS = [{"field": "id"}]


def _ignore(_value: Any) -> str:
    return "/admin"


@pytest.fixture(autouse=True)
def _ui_slot():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_data_grid_keyboard_test")):
        yield


@pytest.mark.parametrize(
    "click_action",
    [
        {"row_click_to": _ignore},
        {"link_columns": {"id": _ignore}},
        {"on_cell_click": _ignore},
        {"on_row_click": _ignore},
    ],
    ids=lambda action: next(iter(action)),
)
def test_a_clickable_grid_clicks_the_focused_cell_on_enter(click_action):
    handler = c.data_grid(_COLUMNS, [], **click_action).options[":onCellKeyDown"]

    assert "p.event.key === 'Enter'" in handler
    assert "p.event.target.click()" in handler


def test_a_grid_that_opens_nothing_leaves_the_keys_alone():
    assert ":onCellKeyDown" not in c.data_grid(_COLUMNS, []).options
