"""The AI Usage detail view shows what an operator needs for a failed call (#448 D6).

The detail card iterates the same column config as the list, so a field missing
from it was unreachable in the admin even though the DTO carried it. The extra
fields are ``hidden``: detail only, so the already wide grid does not grow.
"""

from __future__ import annotations

from datetime import datetime

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src.ai_usage.domain.dtos.ai_usage_dto import AiUsageDTO  # noqa: E402
from src.ai_usage.interface.admin.configs.ai_usage_admin_config import (  # noqa: E402
    ai_usage_admin_page,
)

_DETAIL_ONLY = {
    "duration_ms": "Duration (ms)",
    "error_code": "Error Code",
    "input_tokens": "Input Tokens",
    "output_tokens": "Output Tokens",
    "external_prompt_ref": "External Prompt Ref",
    "trace_id": "Trace ID",
}


@pytest.fixture(autouse=True)
def _ui_slot():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_ai_usage_detail_test")) as client:
        yield client


def _failed_call() -> AiUsageDTO:
    now = datetime(2026, 12, 1, 9, 30)
    return AiUsageDTO(
        id=7,
        call_id="call-7",
        agent_name="docs_answer_agent",
        model="openai:test",
        status="error",
        occurred_at=now,
        duration_ms=4321,
        input_tokens=1200,
        output_tokens=0,
        cache_read_tokens=0,
        cache_write_tokens=0,
        reasoning_tokens=0,
        total_tokens=1200,
        requests=1,
        external_prompt_ref="prompts/docs_answer@3",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        error_code="LLM_PROVIDER_ERROR",
        usage_metadata={"raw": "not-for-display"},
        created_at=now,
    )


def test_detail_shows_the_diagnostic_fields(_ui_slot):
    ai_usage_admin_page.render_detail_card(_failed_call())

    texts = [e.text for e in _ui_slot.elements.values() if isinstance(e, ui.label)]
    shown = dict(zip(texts[::2], texts[1::2], strict=True))

    assert {label: shown.get(label) for label in _DETAIL_ONLY.values()} == {
        "Duration (ms)": "4321",
        "Error Code": "LLM_PROVIDER_ERROR",
        "Input Tokens": "1200",
        "Output Tokens": "0",
        "External Prompt Ref": "prompts/docs_answer@3",
        "Trace ID": "4bf92f3577b34da6a3ce929d0e0e4736",
    }
    assert not any("not-for-display" in text for text in texts)


def test_diagnostic_fields_stay_out_of_the_list_grid():
    grid_fields = {col["field"] for col in ai_usage_admin_page.build_column_defs()}

    assert grid_fields.isdisjoint(_DETAIL_ONLY)
