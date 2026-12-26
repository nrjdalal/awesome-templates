from collections.abc import Collection

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Response, WebSocket

from src.auth.application.use_cases.auth_use_case import AuthUseCase
from src.auth.interface.server.dependencies.auth_dependencies import get_current_user

from ....domain.services.streaming_chat_service import StreamingChatService
from ....domain.value_objects.answer_limits import AnswerLimits
from ....domain.value_objects.connection_limits import ConnectionLimits
from ....infrastructure.di.streaming_chat_container import StreamingChatContainer
from ..connections.streaming_chat_connection import StreamingChatConnection
from ..responses.answer_stream_response import AnswerStreamResponse
from ..schemas.streaming_chat_schema import AnswerRequest

router = APIRouter()


def _is_origin_allowed(origin: str | None, allowed: Collection[str]) -> bool:
    # Only browsers send an Origin, and they send it for their own site too.
    # CORSMiddleware does not look at WebSockets, so nothing else checks it.
    return origin is None or "*" in allowed or origin in allowed


@router.websocket("/streaming-chat/ws")
@inject
async def streaming_chat(
    websocket: WebSocket,
    service: StreamingChatService = Depends(
        Provide[StreamingChatContainer.streaming_chat_service]
    ),
    auth_use_case: AuthUseCase = Depends(Provide[StreamingChatContainer.auth_use_case]),
    allowed_origins: Collection[str] = Depends(
        Provide[StreamingChatContainer.allowed_origins]
    ),
    limits: ConnectionLimits = Depends(
        Provide[StreamingChatContainer.connection_limits]
    ),
) -> None:
    if not _is_origin_allowed(websocket.headers.get("origin"), allowed_origins):
        await websocket.close()  # before accept(): the client gets HTTP 403
        return
    await websocket.accept()
    await StreamingChatConnection(websocket, service, auth_use_case, limits).run()


@router.post(
    "/streaming-chat/answers",
    summary="Answer a question as server-sent events",
    description="`/asyncapi` describes the events.",
    # Not AnswerStreamResponse: OpenAPI would then call the errors event streams too.
    response_class=Response,
    responses={200: {"content": {"text/event-stream": {}}}},
    # Before the stream starts, not in the endpoint: a refusal is a normal 401.
    dependencies=[Depends(get_current_user)],
)
@inject
async def stream_answer(
    question: AnswerRequest,
    service: StreamingChatService = Depends(
        Provide[StreamingChatContainer.streaming_chat_service]
    ),
    limits: AnswerLimits = Depends(Provide[StreamingChatContainer.answer_limits]),
) -> AnswerStreamResponse:
    return AnswerStreamResponse(service.stream_answer(question.text), limits)
