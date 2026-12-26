import asyncio
from collections.abc import AsyncGenerator

import structlog
from fastapi.responses import StreamingResponse

from ....domain.value_objects.answer_limits import AnswerLimits
from ..schemas.streaming_chat_schema import (
    AnswerDeltaMessage,
    AnswerDoneMessage,
    AnswerEvent,
    AnswerFailedMessage,
)

_logger = structlog.stdlib.get_logger(__name__)


def _event(message: AnswerEvent) -> str:
    # JSON escapes line breaks, so the data always fits on one line.
    return f"data: {message.model_dump_json(by_alias=True)}\n\n"


class AnswerTimeout(Exception):
    """The answer as a whole took longer than its limit."""


async def _next_piece(pieces: AsyncGenerator[str], deadline: float) -> str | None:
    limit = asyncio.timeout_at(deadline)
    try:
        async with limit:
            return await anext(pieces, None)
    except TimeoutError:
        if limit.expired():
            raise AnswerTimeout from None
        raise


class AnswerStreamResponse(StreamingResponse):
    """An answer as server-sent events."""

    media_type = "text/event-stream"

    def __init__(self, pieces: AsyncGenerator[str], limits: AnswerLimits) -> None:
        super().__init__(
            self._events(pieces, limits),
            # nginx collects a response before it passes it on, unless told not to.
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @staticmethod
    async def _events(
        pieces: AsyncGenerator[str], limits: AnswerLimits
    ) -> AsyncGenerator[str]:
        # No exception may leave this method. Status 200 is already sent, so the
        # exception handlers cannot answer, and they would put the text of the
        # exception, which can repeat the question, into the log and the alert.
        deadline = asyncio.get_running_loop().time() + limits.answer_seconds
        try:
            # The limit is applied piece by piece. Around a ``yield`` it would cancel
            # the code that sends the event, not the answer.
            while (piece := await _next_piece(pieces, deadline)) is not None:
                yield _event(AnswerDeltaMessage(text=piece))
            yield _event(AnswerDoneMessage())
        except Exception as exc:
            _logger.error(
                "streaming_chat_answer_failed", exception_type=type(exc).__name__
            )
            timed_out = isinstance(exc, AnswerTimeout)
            code = "ANSWER_TIMEOUT" if timed_out else "INTERNAL_ERROR"
            yield _event(AnswerFailedMessage(code=code))
