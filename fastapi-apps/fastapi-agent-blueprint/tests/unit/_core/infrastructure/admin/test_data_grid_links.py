"""``c.data_grid(link_columns=...)``: a cell that opens its own page (#457)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._core.infrastructure.admin import components as c  # noqa: E402

_LINKS = {"request_id": lambda value: f"/admin/run/{value}"}
_COLUMNS = [{"field": "id"}, {"field": "request_id"}]


@pytest.fixture(autouse=True)
def _ui_slot():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_data_grid_links_test")):
        yield


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    routes: list[str] = []
    monkeypatch.setattr(ui, "navigate", SimpleNamespace(to=routes.append))
    return routes


def _click(grid: ui.aggrid, column: str, row: dict[str, Any]) -> None:
    (listener,) = [
        item
        for item in grid._event_listeners.values()  # noqa: SLF001
        if item.type == "cellClicked"
    ]
    assert listener.handler is not None
    listener.handler(
        SimpleNamespace(args={"colId": column, "value": row[column], "data": row})
    )


def test_linked_cell_opens_its_own_route_and_the_rest_the_row(opened):
    grid = c.data_grid(
        _COLUMNS,
        [],
        link_columns=_LINKS,
        row_click_to=lambda row: f"/admin/row/{row['id']}",
    )

    _click(grid, "request_id", {"id": 1, "request_id": "r"})
    _click(grid, "id", {"id": 1, "request_id": "r"})
    _click(grid, "request_id", {"id": 2, "request_id": None})

    assert opened == ["/admin/run/r", "/admin/row/1", "/admin/row/2"]


def test_without_a_row_route_only_a_linked_value_does_something(opened):
    grid = c.data_grid(_COLUMNS, [], link_columns=_LINKS)

    _click(grid, "id", {"id": 1, "request_id": "r"})
    _click(grid, "request_id", {"id": 2, "request_id": None})
    assert opened == []

    _click(grid, "request_id", {"id": 1, "request_id": "r"})
    assert opened == ["/admin/run/r"]


def test_only_cells_with_a_value_look_like_links():
    plain, linked = c.data_grid(_COLUMNS, [], link_columns=_LINKS).options["columnDefs"]

    assert "cellClassRules" not in plain
    # AG Grid evaluates the expression per cell; empty cells get no class.
    assert set(linked["cellClassRules"].values()) == {"!!value"}
    assert "nicegui-link" in linked["cellClassRules"]
    assert _COLUMNS == [{"field": "id"}, {"field": "request_id"}]
