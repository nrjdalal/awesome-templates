"""Which workflow the container selects (#455, ADR 042)."""

from __future__ import annotations

import pytest

from src._apps.server.di.container import create_server_container
from src._core.config import settings
from src.research_assistant.infrastructure.di import research_assistant_container
from src.research_assistant.infrastructure.workflow.unavailable_research_workflow import (
    UnavailableResearchWorkflow,
)


def test_without_the_extra_the_workflow_is_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(research_assistant_container, "find_spec", lambda name: None)
    research = create_server_container().research_assistant_container()
    assert isinstance(research.workflow(), UnavailableResearchWorkflow)


def test_without_an_llm_the_workflow_runs_on_the_stub_model(monkeypatch) -> None:
    pytest.importorskip("pydantic_ai")
    from pydantic_ai.models.test import TestModel

    from src.research_assistant.infrastructure.workflow.pydantic_graph_research_workflow import (
        PydanticGraphResearchWorkflow,
    )

    monkeypatch.setattr(settings, "llm_provider", None)
    monkeypatch.setattr(settings, "llm_model", None)
    container = create_server_container()
    workflow = container.research_assistant_container().workflow()
    assert isinstance(workflow, PydanticGraphResearchWorkflow)
    assert isinstance(container.core_container().llm_model(), TestModel)
    assert TestModel().model_name == research_assistant_container._STUB_MODEL_NAME  # noqa: SLF001
