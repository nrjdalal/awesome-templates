from __future__ import annotations

from typing import Protocol, runtime_checkable

from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO


@runtime_checkable
class ResearchWorkflowProtocol(Protocol):
    """Answers a question by running the research workflow once.

    Bundled implementations (``src/research_assistant/infrastructure/workflow/``):
    - ``PydanticGraphResearchWorkflow`` — classify → retrieve → summarise →
      answer, on the configured LLM or on the core stub model.
    - ``UnavailableResearchWorkflow`` — used without the ``pydantic-ai`` extra.
    """

    async def run(self, question: str) -> ResearchAnswerDTO: ...
