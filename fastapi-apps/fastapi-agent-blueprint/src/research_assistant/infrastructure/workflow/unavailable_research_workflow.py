from __future__ import annotations

import structlog

from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO
from src.research_assistant.domain.exceptions.research_exceptions import (
    ResearchWorkflowUnavailableException,
)

_logger = structlog.stdlib.get_logger(__name__)


class UnavailableResearchWorkflow:
    """Used without the ``pydantic-ai`` extra, which the graph and the stub model
    both come from. The server still boots; asking a question returns 503.
    """

    def __init__(self) -> None:
        _logger.warning(
            "research_workflow_unavailable",
            missing_extra="pydantic-ai",
            install_with="uv sync --extra pydantic-ai",
        )

    async def run(self, question: str) -> ResearchAnswerDTO:
        _ = question
        raise ResearchWorkflowUnavailableException()
