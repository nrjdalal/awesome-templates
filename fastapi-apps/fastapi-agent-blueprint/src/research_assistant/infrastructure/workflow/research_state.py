"""State and dependencies of the research graph.

Separate from ``research_graph.py`` because that module imports
``pydantic-graph``; this one must stay importable without it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final, get_args

from src._core.domain.dtos.rag import QueryAnswerDTO
from src._core.domain.services.rag_pipeline import RagPipeline
from src.classification.domain.protocols.classifier_protocol import ClassifierProtocol
from src.research_assistant.domain.dtos.research_dto import QuestionType
from src.research_assistant.domain.protocols.summary_agent_protocol import (
    SummaryAgentProtocol,
)

QUESTION_TYPES: Final[tuple[QuestionType, ...]] = get_args(QuestionType)


@dataclass
class ResearchState:
    """What the steps have found so far. One instance per run."""

    question: str
    question_type: QuestionType = "general"
    retrieved: QueryAnswerDTO = field(default_factory=lambda: QueryAnswerDTO(answer=""))
    retrieved_count: int = 0
    summary: str = ""


@dataclass(frozen=True)
class ResearchDeps:
    classifier: ClassifierProtocol
    rag_pipeline: RagPipeline[Any]
    summary_agent: SummaryAgentProtocol
    # The workflow agent's own model call.
    write_answer: Callable[[ResearchState], Awaitable[str]]
