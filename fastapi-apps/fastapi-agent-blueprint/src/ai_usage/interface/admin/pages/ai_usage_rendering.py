"""How the standard AI Usage pages differ from ``BaseAdminPage`` (#457).

Kept apart from the config, which only declares, and from the routes, which import
the config.
"""

from __future__ import annotations

from urllib.parse import quote

from nicegui import ui

from src._core.infrastructure.admin import components as c
from src._core.infrastructure.admin.base_admin_page import BaseAdminPage
from src._core.infrastructure.admin.navigation import link


def call_tree_path(request_id: str) -> str:
    """The call-tree page of one request. The ID comes from callers, so quote it."""
    return f"/admin/ai_usage/request/{quote(request_id, safe='')}"


class AiUsageAdminPage(BaseAdminPage):
    """The standard pages, with the request ID leading to the call tree."""

    def render_grid(self, dtos: list) -> None:
        c.data_grid(
            self.build_column_defs(),
            self.build_row_data(dtos, self.get_masked_field_names()),
            row_click_to=lambda row: f"/admin/{self.domain_name}/{row['id']}",
            link_columns={"request_id": call_tree_path},
        )

    def render_detail_card(self, dto) -> None:
        if dto.request_id:
            link("View all calls of this request", call_tree_path(dto.request_id))
        super().render_detail_card(dto)
