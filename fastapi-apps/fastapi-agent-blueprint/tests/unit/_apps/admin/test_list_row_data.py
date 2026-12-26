"""What each list page sends to the browser: its columns, nothing else (#480)."""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src.ai_usage.interface.admin.configs.ai_usage_admin_config import (  # noqa: E402
    ai_usage_admin_page,
)
from src.docs.interface.admin.configs.docs_admin_config import (  # noqa: E402
    docs_admin_page,
)
from src.user.interface.admin.configs.user_admin_config import (  # noqa: E402
    user_admin_page,
)
from tests.factories.ai_usage_factory import make_ai_usage_dto  # noqa: E402
from tests.factories.docs_factory import make_document_dto  # noqa: E402
from tests.factories.user_factory import make_user_dto  # noqa: E402

_LISTS = [
    (ai_usage_admin_page, make_ai_usage_dto),
    (docs_admin_page, make_document_dto),
    (user_admin_page, make_user_dto),
]


@pytest.mark.parametrize(
    ("page", "make_dto"), _LISTS, ids=[page.domain_name for page, _ in _LISTS]
)
def test_list_grid_receives_only_its_columns(page, make_dto):
    with Client(Page("/_list_row_data_test")) as client:
        page.render_grid([make_dto()])

    [grid] = [e for e in client.elements.values() if isinstance(e, ui.aggrid)]
    [row] = grid.options["rowData"]
    columns = {column["field"] for column in grid.options["columnDefs"]}

    # Every column has its value, and ``id`` (a row click reads it) is one.
    assert set(row) == columns
    assert "id" in row
