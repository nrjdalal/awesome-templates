"""How admin pages show values, and what they send to the browser (#448)."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import BaseModel

from src._core.infrastructure.admin.base_admin_page import BaseAdminPage, ColumnConfig
from src._core.infrastructure.admin.formatting import (
    format_amount,
    format_timestamp,
)

pytest.importorskip("nicegui")


class _DTO(BaseModel):
    id: int
    secret: str
    pin: str
    tokens: int
    cost: Decimal | None
    flag: bool
    at: datetime | date


def _page() -> BaseAdminPage:
    return BaseAdminPage(
        domain_name="t",
        display_name="T",
        columns=[
            ColumnConfig(field_name="id", header_name="ID"),
            ColumnConfig(
                field_name="secret", header_name="Secret", masked=True, hidden=True
            ),
            ColumnConfig(field_name="pin", header_name="Pin", masked=True),
            ColumnConfig(field_name="tokens", header_name="Tokens", count=True),
            ColumnConfig(field_name="cost", header_name="Cost"),
            ColumnConfig(field_name="flag", header_name="Flag"),
            ColumnConfig(field_name="at", header_name="At (UTC)"),
        ],
    )


def _dto(**overrides) -> _DTO:
    values = {
        "id": 1234,
        "secret": "hunter2",
        "pin": "9999",
        "tokens": 9_876_543_210,
        "cost": Decimal("0.0000012000"),
        "flag": False,
        "at": datetime(2026, 11, 17, 3, 2, 1, 987654),
    }
    return _DTO(**{**values, **overrides})


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 11, 17, 3, 2, 1, 987654),
        datetime(2026, 11, 17, 3, 2, 1, tzinfo=UTC),
        datetime(2026, 11, 17, 12, 2, 1, tzinfo=timezone(timedelta(hours=9))),
    ],
)
def test_timestamps_look_the_same_with_or_without_a_zone(value):
    assert format_timestamp(value) == "2026-11-17 03:02:01"


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("0E-10", "0"),
        ("0.0000000001", "0.0000000001"),
        ("0.0000012000", "0.0000012"),
        ("12.0000000000", "12"),
        ("100", "100"),
        ("9999999999.9999999999", "9999999999.9999999999"),
    ],
)
def test_amounts_lose_only_trailing_zeros(value, shown):
    assert format_amount(Decimal(value)) == shown


def test_hidden_masked_field_never_reaches_the_browser():
    row = _page().build_row_data([_dto()], {"secret", "pin"})[0]

    assert "secret" not in row
    assert "hunter2" not in str(row)
    # A masked column that is on screen keeps its placeholder.
    assert row["pin"] == "****"


def test_row_data_holds_only_the_columns_on_screen_and_id():
    page = BaseAdminPage(
        domain_name="t",
        display_name="T",
        columns=[
            ColumnConfig(field_name="pin", header_name="Pin", masked=True),
            ColumnConfig(field_name="tokens", header_name="Tokens"),
            ColumnConfig(field_name="cost", header_name="Cost", hidden=True),
        ],
    )

    [row] = page.build_row_data([_dto()], {"pin"})

    # ``id`` opens the detail page, with or without an ID column. ``cost`` is a
    # detail-only column; ``secret``, ``flag`` and ``at`` are not columns at all.
    assert row == {"id": 1234, "pin": "****", "tokens": 9_876_543_210}


def test_row_data_keeps_raw_numbers_and_booleans():
    row = _page().build_row_data([_dto()], {"secret", "pin"})[0]

    assert row["tokens"] == 9_876_543_210
    assert row["flag"] is False
    assert row["at"] == "2026-11-17 03:02:01"


def _grid(rows, columns=None):
    from nicegui.client import Client
    from nicegui.page import page as Page

    from src._core.infrastructure.admin import components as c

    with Client(Page("/_value_display_test")):
        return c.data_grid(
            columns or [{"field": name} for name in rows[0]], rows
        ).options


def test_grid_has_no_selection_control_unless_asked():
    assert "rowSelection" not in _grid([{"id": 1}])


def test_grid_shows_booleans_as_words_and_filters_by_them():
    options = _grid([{"flag": True}, {"flag": False}])
    column = options["columnDefs"][0]

    assert column["valueFormatter"] == "value == null ? '' : value ? 'Yes' : 'No'"
    assert "'Yes'" in column["filterValueGetter"]
    assert column["cellDataType"] is False
    assert [row["flag"] for row in options["rowData"]] == [True, False]


def test_grid_sends_amounts_as_exact_text_sorted_as_numbers():
    rows = [
        {"cost": Decimal("9999999999.9999999999")},
        {"cost": Decimal("0E-10")},
        {"cost": None},
    ]
    options = _grid(rows)
    column = options["columnDefs"][0]

    assert [row["cost"] for row in options["rowData"]] == [
        "9999999999.9999999999",
        "0",
        None,
    ]
    assert column["filter"] == "agNumberColumnFilter"
    assert "Number" in column[":comparator"]
    assert rows[1]["cost"] == Decimal("0E-10"), "caller's rows are not mutated"


def test_count_columns_are_grouped_but_ids_are_not():
    columns = {c["field"]: c for c in _page().build_column_defs()}

    assert "toLocaleString" in columns["tokens"]["valueFormatter"]
    assert "valueFormatter" not in columns["id"]


def test_detail_card_formats_values_and_leaves_out_hidden_masked_fields():
    from nicegui import ui
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_value_detail_test")) as client:
        _page().render_detail_card(_dto(at=date(2026, 1, 2), flag=True))
        texts = [e.text for e in client.elements.values() if isinstance(e, ui.label)]

    assert "Secret" not in texts
    for shown in ["1234", "9,876,543,210", "0.0000012", "Yes", "****"]:
        assert shown in texts
