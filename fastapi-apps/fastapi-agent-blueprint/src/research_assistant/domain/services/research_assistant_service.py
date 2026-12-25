from __future__ import annotations

from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO
from src.research_assistant.domain.protocols.research_workflow_protocol import (
    ResearchWorkflowProtocol,
)


class ResearchAssistantService:
    """Domain entry point for the reference multi-agent workflow (ADR 067).

    The flow and every provider call live behind ``ResearchWorkflowProtocol``;
    LLM exceptions propagate to the server's exception handlers.
    """

    def __init__(self, workflow: ResearchWorkflowProtocol) -> None:
        self._workflow = workflow

    async def ask(self, question: str) -> ResearchAnswerDTO:
        return await self._workflow.run(question)
