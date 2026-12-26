"""The SSE endpoint: ``POST /v1/streaming-chat/answers``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from dependency_injector import providers
from httpx import ASGITransport, AsyncClient
from structlog.testing import capture_logs

from examples.streaming_chat.domain.value_objects.answer_limits import AnswerLimits
from src._core.exceptions.base_exception import BaseCustomException

from .conftest import Example

DELTA = {"type": "answer_delta", "text": "piece"}
DONE = {"type": "answer_done"}
TIMED_OUT = {"type": "answer_failed", "code": "ANSWER_TIMEOUT"}
BROKEN = {"type": "answer_failed", "code": "INTERNAL_ERROR"}


def use_answer(
    example: Example, stream_answer: Callable[[str], AsyncGenerator[str]]
) -> None:
    service = SimpleNamespace(stream_answer=stream_answer)
    example.container.streaming_chat_service.override(providers.Object(service))


class TestAnswer:
    @pytest.mark.asyncio
    async def test_the_answer_arrives_in_pieces(self, example: Example):
        with capture_logs() as logs:
            async with example.request_answer("is it\non?") as client:
                pass

        assert client.status == 200
        assert client.headers["content-type"].startswith("text/event-stream")
        assert client.headers["cache-control"] == "no-cache"
        assert client.headers["x-accel-buffering"] == "no"
        assert client.events == [
            {"type": "answer_delta", "text": "You "},
            {"type": "answer_delta", "text": "asked: "},
            {"type": "answer_delta", "text": "is "},
            {"type": "answer_delta", "text": "it "},
            {"type": "answer_delta", "text": "on? "},
            DONE,
        ]
        assert client.complete
        assert logs == []

    @pytest.mark.asyncio
    async def test_a_line_break_in_a_piece_does_not_break_the_event(
        self, example: Example
    ):
        async def lines(question: str) -> AsyncGenerator[str]:
            yield "one\n\ndata: two\r\n"

        use_answer(example, lines)
        async with example.request_answer("hello") as client:
            pass
        assert client.events[0]["text"] == "one\n\ndata: two\r\n"

    @pytest.mark.asyncio
    async def test_an_empty_piece_does_not_end_the_answer(self, example: Example):
        async def pieces(question: str) -> AsyncGenerator[str]:
            yield ""
            yield "piece"

        use_answer(example, pieces)
        async with example.request_answer("hello") as client:
            pass
        assert client.events == [{"type": "answer_delta", "text": ""}, DELTA, DONE]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("body", "status"),
        [
            ({"text": "x" * 2000}, 200),
            ({"text": "x" * 2001}, 422),
            ({"text": ""}, 422),
            ({}, 422),
        ],
    )
    async def test_the_question_has_the_limits_of_the_websocket(
        self, example: Example, body: dict[str, Any], status: int
    ):
        transport = ASGITransport(app=example.app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/v1/streaming-chat/answers", json=body)
        assert response.status_code == status

    @pytest.mark.asyncio
    async def test_a_client_that_leaves_stops_the_answer(self, example: Example):
        stopped = []

        async def endless(question: str) -> AsyncGenerator[str]:
            try:
                yield "piece"
                await asyncio.Event().wait()
            finally:
                stopped.append(True)

        use_answer(example, endless)
        with capture_logs() as logs:
            async with example.request_answer("hello") as client:
                await client.receive_first_event()
                client.leave()

        assert stopped == [True]
        assert client.events == [DELTA]
        assert logs == []  # leaving is no error


class TestTimeLimit:
    def test_the_default_is_the_documented_one(self):
        assert AnswerLimits() == AnswerLimits(answer_seconds=120)

    @pytest.mark.asyncio
    async def test_an_answer_that_takes_too_long_is_stopped(self, example: Example):
        stopped = []

        async def stalled(question: str) -> AsyncGenerator[str]:
            try:
                yield "piece"  # without waiting, so within any limit
                await asyncio.Event().wait()
            finally:
                stopped.append(True)

        use_answer(example, stalled)
        example.set_answer_seconds(0)
        with capture_logs() as logs:
            async with example.request_answer("hello") as client:
                pass

        # The limit ran out while the first piece was being sent. The client
        # still gets that piece, the reason, and a proper end.
        assert client.events == [DELTA, TIMED_OUT]
        assert client.complete
        assert stopped == [True]
        assert [(log["event"], log["exception_type"]) for log in logs] == [
            ("streaming_chat_answer_failed", "AnswerTimeout")
        ]

    @pytest.mark.asyncio
    async def test_a_timeout_inside_the_service_is_an_error_not_a_limit(
        self, example: Example
    ):
        async def slow(question: str) -> AsyncGenerator[str]:
            raise TimeoutError
            yield

        use_answer(example, slow)
        async with example.request_answer("hello") as client:
            pass
        assert client.events == [BROKEN]


class TestErrors:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("pieces", [0, 1], ids=["at the start", "halfway"])
    @pytest.mark.parametrize(
        "error",
        [
            lambda question: RuntimeError(f"cannot answer {question}"),
            lambda question: BaseCustomException(
                status_code=503, message=question, error_code="LLM_UNAVAILABLE"
            ),
        ],
        ids=["unexpected", "curated"],
    )
    async def test_an_error_reaches_neither_the_client_nor_the_log_with_its_text(
        self, example: Example, error: Callable[[str], Exception], pieces: int
    ):
        async def broken(question: str) -> AsyncGenerator[str]:
            for _ in range(pieces):
                yield "piece"
            raise error(question)

        use_answer(example, broken)
        with capture_logs() as logs:
            async with example.request_answer("PRIVATE") as client:
                pass

        assert client.events == [DELTA] * pieces + [BROKEN]
        assert client.complete
        assert len(logs) == 1
        assert logs[0] == {
            "event": "streaming_chat_answer_failed",
            "log_level": "error",
            "exception_type": type(error("")).__name__,
        }
