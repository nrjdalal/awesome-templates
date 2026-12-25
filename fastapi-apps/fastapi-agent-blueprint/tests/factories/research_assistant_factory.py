from src._core.domain.dtos.rag import CitationDTO, QueryAnswerDTO
from src._core.domain.value_objects.agent_usage_record import AgentUsageRecord
from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO
from src.research_assistant.interface.server.schemas.research_assistant_schema import (
    AskRequest,
)


def make_citation_dto(
    source_title: str = "Guide", excerpt: str = "Install it with uv."
) -> CitationDTO:
    return CitationDTO(source_id="1", source_title=source_title, excerpt=excerpt)


def make_query_answer_dto(
    answer: str = "Use uv.", citations: list[CitationDTO] | None = None
) -> QueryAnswerDTO:
    return QueryAnswerDTO(
        answer=answer,
        citations=[make_citation_dto()] if citations is None else citations,
    )


def make_research_answer_dto(answer: str = "Run uv sync.") -> ResearchAnswerDTO:
    return ResearchAnswerDTO(
        answer=answer,
        question_type="how_to",
        summary="Use uv.",
        citations=[make_citation_dto()],
        retrieved_count=1,
    )


def make_ask_request(question: str = "How do I install it?") -> AskRequest:
    return AskRequest(question=question)


class FakeUsageRecorder:
    """Keeps every ledger record an agent hands over, in completion order."""

    def __init__(self) -> None:
        self.records: list[AgentUsageRecord] = []

    async def record_usage(self, record: AgentUsageRecord) -> AgentUsageRecord:
        self.records.append(record)
        return record

    def by_agent(self) -> dict[str, AgentUsageRecord]:
        return {r.agent_name: r for r in self.records}
