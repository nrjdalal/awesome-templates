from __future__ import annotations

import pytest
from structlog.testing import capture_logs

from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO
from src.research_assistant.domain.exceptions.research_exceptions import (
    ResearchWorkflowUnavailableException,
)
from src.research_assistant.domain.protocols.research_workflow_protocol import (
    ResearchWorkflowProtocol,
)
from src.research_assistant.domain.services.research_assistant_service import (
    ResearchAssistantService,
)
from src.research_assistant.infrastructure.workflow.unavailable_research_workflow import (
    UnavailableResearchWorkflow,
)
from tests.factories.research_assistant_factory import make_research_answer_dto


class _FakeWorkflow:
    def __init__(self) -> None:
        self.questions: list[str] = []

    async def run(self, question: str) -> ResearchAnswerDTO:
        self.questions.append(question)
        return make_research_answer_dto()


async def test_ask_runs_the_workflow_once_with_the_question() -> None:
    workflow = _FakeWorkflow()
    result = await ResearchAssistantService(workflow).ask("How?")
    assert workflow.questions == ["How?"]
    assert result == make_research_answer_dto()


async def test_unavailable_workflow_raises_503() -> None:
    workflow = UnavailableResearchWorkflow()
    assert isinstance(workflow, ResearchWorkflowProtocol)
    with pytest.raises(ResearchWorkflowUnavailableException) as exc:
        await ResearchAssistantService(workflow).ask("How?")
    assert exc.value.status_code == 503


def test_install_hint_goes_to_the_server_log_only() -> None:
    with capture_logs() as logs:
        UnavailableResearchWorkflow()
    [entry] = logs
    assert entry["log_level"] == "warning"
    assert entry["event"] == "research_workflow_unavailable"
    assert entry["install_with"] == "uv sync --extra pydantic-ai"
    assert "uv sync" not in str(ResearchWorkflowUnavailableException())
