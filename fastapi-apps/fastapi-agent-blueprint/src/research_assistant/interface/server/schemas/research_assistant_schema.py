from pydantic import Field

from src._core.application.dtos.base_request import BaseRequest
from src._core.application.dtos.base_response import BaseResponse
from src.research_assistant.domain.dtos.research_dto import QuestionType


class AskRequest(BaseRequest):
    question: str = Field(
        ..., min_length=1, max_length=2_000, description="User question"
    )


class ResearchCitationResponse(BaseResponse):
    source_id: str
    source_title: str
    excerpt: str
    distance: float | None = None


class AskResponse(BaseResponse):
    answer: str
    question_type: QuestionType
    summary: str
    citations: list[ResearchCitationResponse]
    retrieved_count: int
