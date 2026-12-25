from typing import Literal

from pydantic import BaseModel, Field

from src._core.domain.dtos.rag import CitationDTO

QuestionType = Literal["factual", "how_to", "comparison", "troubleshooting", "general"]


class ResearchAnswerDTO(BaseModel):
    """Result of one research run."""

    answer: str = Field(..., description="Final answer text")
    question_type: QuestionType = Field(
        ..., description="What kind of question the classify step found"
    )
    summary: str = Field(..., description="Research notes the answer is based on")
    citations: list[CitationDTO] = Field(
        default_factory=list, description="Retrieved sources, closest first"
    )
    retrieved_count: int = Field(..., ge=0, description="Chunks retrieved")
