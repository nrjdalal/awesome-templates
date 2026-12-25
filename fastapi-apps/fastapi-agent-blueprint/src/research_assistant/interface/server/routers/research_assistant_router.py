from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends

from src._core.application.dtos.base_response import SuccessResponse
from src.auth.interface.server.dependencies.auth_dependencies import get_current_user
from src.research_assistant.domain.services.research_assistant_service import (
    ResearchAssistantService,
)
from src.research_assistant.infrastructure.di.research_assistant_container import (
    ResearchAssistantContainer,
)
from src.research_assistant.interface.server.schemas.research_assistant_schema import (
    AskRequest,
    AskResponse,
    ResearchCitationResponse,
)

# Router-level auth: one request makes four LLM calls and returns document
# excerpts, so nothing here may be public.
router = APIRouter(dependencies=[Depends(get_current_user)])


@router.post(
    "/research-assistant/ask",
    summary="Answer a question with the research workflow",
    response_model=SuccessResponse[AskResponse],
    response_model_exclude={"pagination"},
)
@inject
async def ask(
    item: AskRequest,
    research_assistant_service: ResearchAssistantService = Depends(
        Provide[ResearchAssistantContainer.research_assistant_service]
    ),
) -> SuccessResponse[AskResponse]:
    result = await research_assistant_service.ask(item.question)
    return SuccessResponse(
        data=AskResponse(
            **result.model_dump(exclude={"citations"}),
            citations=[
                ResearchCitationResponse(**c.model_dump()) for c in result.citations
            ],
        )
    )
