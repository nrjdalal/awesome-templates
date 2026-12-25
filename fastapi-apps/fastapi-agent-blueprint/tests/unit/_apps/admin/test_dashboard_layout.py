"""Both stat-card rows of the dashboard line up (#448 D11).

A Quasar ``q-gutter-*`` row inside a ``q-gutter-*`` column loses its negative
margin to the parent's child margin, so one row sat 16px right of the other and
wrapped to one card per line on a phone. NiceGUI rows and columns already carry
a gap, which is the only spacing these need.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._apps.admin.dashboard_metrics import (  # noqa: E402
    AiUsageMetrics,
    DashboardMetrics,
    DomainCount,
)
from src._apps.admin.pages.dashboard import _render_main_column  # noqa: E402
from src._core.infrastructure.admin.theme import AdminClasses  # noqa: E402


def test_stat_card_rows_and_their_column_carry_no_gutter():
    from nicegui.client import Client
    from nicegui.page import page as Page

    metrics = DashboardMetrics(
        infra=[],
        domain_counts=[DomainCount("user", "User", "person", 3)],
        growth=[],
        ai_usage=AiUsageMetrics(calls=5, failures=1, total_tokens=10),
    )
    with Client(Page("/_dashboard_layout_test")) as client:
        _render_main_column(metrics)
        cards = [
            element
            for element in client.elements.values()
            if AdminClasses.STAT_CARD in element.classes
        ]
        rows = {card.parent_slot.parent for card in cards if card.parent_slot}
        (column,) = [e for e in client.elements.values() if "col-md-8" in e.classes]

    assert len(cards) == 5
    assert len(rows) == 2
    assert all(isinstance(row, ui.row) for row in rows)
    for element in [*rows, column]:
        assert not [name for name in element.classes if name.startswith("q-gutter")]
