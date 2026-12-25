"""The audit detail dialog shows an absent state as text, not as JSON (#448 D13).

``(none)`` went through the JSON highlighter, which marked its characters as
invalid tokens.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._apps.admin.pages.audit_log import _open_detail_dialog  # noqa: E402
from src._core.infrastructure.admin.audit import AdminAction, AuditResult  # noqa: E402
from src._core.infrastructure.admin.audit.dtos.audit_log_dto import (  # noqa: E402
    AuditLogDTO,
)


def _open(**states) -> list:
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_audit_dialog_test")) as client:
        _open_detail_dialog(
            AuditLogDTO(
                id=1,
                admin_username="ops",
                action=AdminAction.LOGIN,
                domain="auth",
                result=AuditResult.SUCCESS,
                **states,
            )
        )
        return list(client.elements.values())


def _code_blocks(elements) -> list[str]:
    return [e.content for e in elements if isinstance(e, ui.code)]


def _labels(elements) -> list[str]:
    return [e.text for e in elements if isinstance(e, ui.label)]


def test_absent_states_are_plain_labels():
    elements = _open()

    assert _code_blocks(elements) == []
    assert _labels(elements).count("(none)") == 2


def test_a_recorded_state_is_still_highlighted_json():
    elements = _open(after_state={"name": "Kim"})

    assert _code_blocks(elements) == ['{\n  "name": "Kim"\n}']
    assert _labels(elements).count("(none)") == 1
