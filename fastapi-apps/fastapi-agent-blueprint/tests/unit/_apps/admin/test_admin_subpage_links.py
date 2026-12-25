"""The summary and query screens are reachable from their list pages (#448 D7).

The links sit in the list page header, so whoever can open the list sees them.
That is only right while list and target page are gated by the same permission,
which is what the second half checks.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

pytest.importorskip("nicegui")

from src.ai_usage.interface.admin.configs.ai_usage_admin_config import (  # noqa: E402
    ai_usage_admin_page,
)
from src.ai_usage.interface.admin.pages import ai_usage_page  # noqa: E402
from src.docs.interface.admin.configs.docs_admin_config import (  # noqa: E402
    docs_admin_page,
)
from src.docs.interface.admin.pages import docs_page  # noqa: E402

_CASES = [
    pytest.param(
        ai_usage_admin_page,
        "/admin/ai_usage/summary",
        ai_usage_page,
        "ai_usage_list_page",
        "ai_usage_summary_page",
        id="ai_usage-summary",
    ),
    pytest.param(
        docs_admin_page,
        "/admin/docs/query",
        docs_page,
        "docs_list_page",
        "docs_query_page",
        id="docs-query",
    ),
]


@pytest.fixture
def client() -> Iterator:
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_admin_subpage_links_test")) as client:
        yield client


@pytest.mark.parametrize("config, path, module, list_page, target_page", _CASES)
def test_list_page_links_to_the_screen(config, path, module, list_page, target_page):
    assert path in [link.path for link in config.header_links]


@pytest.mark.asyncio
@pytest.mark.parametrize("config, path, module, list_page, target_page", _CASES)
async def test_link_and_target_are_gated_by_the_same_permission(
    monkeypatch, client, config, path, module, list_page, target_page
):
    asked: list[str] = []

    async def refuse(*, page_key: str):
        asked.append(page_key)

    monkeypatch.setattr(module, "require_auth", refuse)

    await getattr(module, list_page)()
    await getattr(module, target_page)()

    assert asked == [config.domain_name, config.domain_name]
    # A refused session renders nothing, so no link leaks past the gate.
    assert not [e for e in client.elements.values() if e.tag == "q-btn"]
