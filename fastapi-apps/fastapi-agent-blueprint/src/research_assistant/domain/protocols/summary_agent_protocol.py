from __future__ import annotations

from typing import Protocol, runtime_checkable

from src._core.domain.dtos.rag import QueryAnswerDTO


@runtime_checkable
class SummaryAgentProtocol(Protocol):
    """Condenses a retrieval result into notes for the final answer."""

    async def summarise(self, question: str, retrieved: QueryAnswerDTO) -> str: ...
