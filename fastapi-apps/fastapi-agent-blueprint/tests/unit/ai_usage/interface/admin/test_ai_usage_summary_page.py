"""/admin/ai_usage/summary: the row without an org, and the stat card icons (#448)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.page import page as Page  # noqa: E402

from src.ai_usage.domain.dtos.ai_usage_dto import (  # noqa: E402
    AiUsageByOrgDTO,
    AiUsageSummaryDTO,
)
from src.ai_usage.interface.admin.pages import ai_usage_page  # noqa: E402

_COUNTS = dict.fromkeys(
    [
        "call_count",
        "request_count",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_tokens",
        "total_tokens",
    ],
    1,
)


class _Service:
    async def get_usage_summary(self):
        return AiUsageSummaryDTO(**_COUNTS), [
            AiUsageByOrgDTO(org_id=None, **_COUNTS),
            AiUsageByOrgDTO(org_id="org-acme", **_COUNTS),
        ]


@pytest.fixture
async def elements(monkeypatch):
    async def session(**_kwargs):
        return SimpleNamespace(user_id=1, username="ops")

    monkeypatch.setattr(ai_usage_page, "require_auth", session)
    monkeypatch.setattr(ai_usage_page, "admin_layout", lambda *a, **k: None)
    monkeypatch.setattr(
        ai_usage_page.ai_usage_admin_page, "_get_service", lambda: _Service()
    )
    with Client(Page("/_ai_usage_summary_test")) as client:
        await ai_usage_page.ai_usage_summary_page()
    return list(client.elements.values())


async def test_calls_without_an_org_are_named(elements):
    [grid] = [e for e in elements if isinstance(e, ui.aggrid)]

    assert [row["org_id"] for row in grid.options["rowData"]] == [
        "(no org)",
        "org-acme",
    ]


async def test_every_stat_card_has_an_icon(elements):
    cards = [e for e in elements if isinstance(e, ui.card)]
    icons = [e.props["name"] for e in elements if isinstance(e, ui.icon)]

    assert len(cards) == len(icons) == 5
