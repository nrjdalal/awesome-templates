"""Column sizing contract of ``c.data_grid`` (#448 D2 / D3 / D4).

NiceGUI turns on AG Grid's ``autoSizeStrategy: fitGridWidth`` unless told not to.
That strategy squeezes every column into the container: explicit widths collapsed
to the 36px AG Grid floor, a 390px viewport showed blank headers with no
horizontal scroll, and ``flex`` columns logged a console warning. The builder
therefore turns it off and gives every column a width it cannot shrink below.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from src._core.infrastructure.admin import components as c  # noqa: E402
from src._core.infrastructure.admin.theme import AdminMetrics  # noqa: E402


@pytest.fixture(autouse=True)
def _ui_slot():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_data_grid_columns_test")):
        yield


def _options(column_defs: list[dict], **kwargs) -> dict:
    return c.data_grid(column_defs, [], **kwargs)._props["options"]


@pytest.mark.parametrize("kwargs", [{}, {"compact": True}, {"auto_height": True}])
def test_grid_never_squeezes_columns_to_fit(kwargs):
    assert "autoSizeStrategy" not in _options([{"field": "id"}], **kwargs)


def test_column_without_a_size_fills_but_keeps_a_readable_minimum():
    (column,) = _options([{"field": "org_id"}])["columnDefs"]

    assert column["flex"] == 1
    assert column["minWidth"] == AdminMetrics.GRID_MIN_COL_WIDTH


def test_explicit_width_is_kept_next_to_flexible_columns():
    fixed, flexible = _options([{"field": "id", "width": 80}, {"field": "name"}])[
        "columnDefs"
    ]

    assert fixed == {"field": "id", "width": 80}
    assert flexible["flex"] == 1


def test_all_fixed_grid_shares_spare_room_without_shrinking():
    """With no flexible column the grid would otherwise stop short of its edge."""
    columns = _options(
        [{"field": "created_at", "width": 200}, {"field": "ip", "width": 130}]
    )["columnDefs"]

    assert [(col["flex"], col["minWidth"]) for col in columns] == [
        (200, 200),
        (130, 130),
    ]


def test_flex_from_the_default_column_definition_is_respected():
    options = _options(
        [{"field": "id", "width": 80}], default_col_def={"flex": 1, "minWidth": 90}
    )

    assert options["columnDefs"] == [{"field": "id", "width": 80}]


def test_caller_column_definitions_are_not_mutated():
    column_defs = [{"field": "id"}, {"field": "ip", "width": 130}]

    _options(column_defs)

    assert column_defs == [{"field": "id"}, {"field": "ip", "width": 130}]
