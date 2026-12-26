import asyncio
from contextlib import aclosing, suppress

import structlog
from fastapi import WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from src._core.exceptions.base_exception import BaseCustomException
from src.auth.application.use_cases.auth_use_case import AuthUseCase

from ....domain.services.streaming_chat_service import StreamingChatService
from ....domain.value_objects.connection_limits import ConnectionLimits
from ..schemas.streaming_chat_schema import (
    AnswerDeltaMessage,
    AnswerDoneMessage,
    AuthMessage,
    ErrorMessage,
    QuestionMessage,
    ReadyMessage,
    ServerMessage,
)

_logger = structlog.stdlib.get_logger(__name__)


class _CloseConnection(Exception):
    """Ends the conversation with a close code and a fixed reason."""

    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


class StreamingChatConnection:
    """One accepted connection, from the first message to the close."""

    def __init__(
        self,
        websocket: WebSocket,
        service: StreamingChatService,
        auth_use_case: AuthUseCase,
        limits: ConnectionLimits,
    ) -> None:
        self._websocket = websocket
        self._service = service
        self._auth_use_case = auth_use_case
        self._limits = limits

    async def run(self) -> None:
        # No exception may leave this method. FastAPI's exception handlers answer
        # with an HTTP response, which an open WebSocket cannot send, and uvicorn
        # then logs the traceback, whose message can repeat what the client sent.
        lifetime = asyncio.timeout(self._limits.connection_seconds)
        try:
            async with lifetime:
                await self._converse()
        except WebSocketDisconnect as exc:
            _logger.info("streaming_chat_closed", by="client", code=exc.code)
        except _CloseConnection as exc:
            await self._close(exc.code, exc.reason)
        except Exception as exc:
            if lifetime.expired():
                await self._close(status.WS_1008_POLICY_VIOLATION, "CONNECTION_TIMEOUT")
                return
            _logger.error("streaming_chat_failed", exception_type=type(exc).__name__)
            await self._close(status.WS_1011_INTERNAL_ERROR, "INTERNAL_ERROR")

    async def _converse(self) -> None:
        token = await self._receive_token()
        await self._check_user(token)
        await self._send(ReadyMessage())

        for _ in range(self._limits.messages):
            raw = await self._receive(self._limits.idle_seconds, "IDLE_TIMEOUT")
            try:
                question = QuestionMessage.model_validate_json(raw)
            except ValidationError:
                await self._send(ErrorMessage(code="INVALID_MESSAGE"))
                continue
            # The token may have expired, or the user may be gone, since the last one.
            await self._check_user(token)
            await self._answer(question)
        raise _CloseConnection(status.WS_1008_POLICY_VIOLATION, "MESSAGE_LIMIT")

    async def _receive_token(self) -> str:
        raw = await self._receive(self._limits.auth_seconds, "AUTH_TIMEOUT")
        try:
            return AuthMessage.model_validate_json(raw).access_token
        except ValidationError:
            raise _CloseConnection(
                status.WS_1008_POLICY_VIOLATION, "UNAUTHORIZED"
            ) from None

    async def _check_user(self, token: str) -> None:
        try:
            user = await self._auth_use_case.get_current_user(token)
        except BaseCustomException as exc:
            if exc.status_code != status.HTTP_401_UNAUTHORIZED:
                raise
            raise _CloseConnection(
                status.WS_1008_POLICY_VIOLATION, "UNAUTHORIZED"
            ) from None
        # As ``get_current_user`` does for a request. It cannot reach another
        # connection: the server runs each one in a task with its own context.
        structlog.contextvars.bind_contextvars(user_id=str(user.id))

    async def _answer(self, question: QuestionMessage) -> None:
        # ``aclosing`` stops the answer at once when the client leaves halfway.
        async with aclosing(self._service.stream_answer(question.text)) as pieces:
            async for piece in pieces:
                await self._send(AnswerDeltaMessage(text=piece))
        await self._send(AnswerDoneMessage())

    async def _receive(self, seconds: float, timeout_reason: str) -> str:
        try:
            async with asyncio.timeout(seconds):
                message = await self._websocket.receive()
        except TimeoutError:
            raise _CloseConnection(
                status.WS_1008_POLICY_VIOLATION, timeout_reason
            ) from None
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message["code"])
        text = message.get("text")
        if text is None:
            raise _CloseConnection(status.WS_1003_UNSUPPORTED_DATA, "TEXT_ONLY")
        if len(text.encode()) > self._limits.message_bytes:
            raise _CloseConnection(status.WS_1009_MESSAGE_TOO_BIG, "MESSAGE_TOO_BIG")
        return text

    async def _send(self, message: ServerMessage) -> None:
        await self._websocket.send_text(message.model_dump_json(by_alias=True))

    async def _close(self, code: int, reason: str) -> None:
        _logger.info("streaming_chat_closed", by="server", code=code, reason=reason)
        with suppress(WebSocketDisconnect):  # the client was faster
            await self._websocket.close(code, reason)
