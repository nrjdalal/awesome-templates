from __future__ import annotations

import json
from typing import Any

import pytest
from dependency_injector import providers
from structlog.testing import capture_logs

from examples.streaming_chat.domain.value_objects.connection_limits import (
    ConnectionLimits,
)
from src._core.exceptions.base_exception import BaseCustomException
from src.auth.domain.exceptions.auth_exceptions import (
    InvalidTokenException,
    TokenExpiredException,
)

from .conftest import TOKEN, AsgiClient, Closed, Example

INVALID = {"type": "error", "code": "INVALID_MESSAGE"}
UNAUTHORIZED = Closed(1008, "UNAUTHORIZED")


async def ask(client: AsgiClient, text: str) -> str:
    """Return the whole answer."""
    client.send(type="question", text=text)
    pieces = []
    while (message := await client.receive()) != {"type": "answer_done"}:
        assert isinstance(message, dict), message
        assert message["type"] == "answer_delta", message
        pieces.append(message["text"])
    assert len(pieces) > 1
    return "".join(pieces).strip()


class TestConversation:
    @pytest.mark.asyncio
    async def test_answers_arrive_in_pieces_until_the_client_leaves(
        self, example: Example
    ):
        with capture_logs() as logs:
            async with example.connect() as client:
                await client.log_in()
                assert await ask(client, "is it on?") == "You asked: is it on?"
                assert await ask(client, "and now?") == "You asked: and now?"
                client.leave()

        # The client closed. Closing again would be an error on a real server.
        assert client.from_app.empty()
        assert [(log["event"], log["by"], log["code"]) for log in logs] == [
            ("streaming_chat_closed", "client", 1000)
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "text",
        [
            "not json",
            "[]",
            '{"type": "unknown"}',
            '{"text": "no type"}',
            '{"type": "question"}',
            '{"type": "question", "text": ""}',
            json.dumps({"type": "question", "text": "x" * 2001}),
            json.dumps({"type": "auth", "accessToken": TOKEN}),
        ],
    )
    async def test_an_invalid_message_is_reported_and_the_conversation_goes_on(
        self, example: Example, text: str
    ):
        async with example.connect() as client:
            await client.log_in()
            client.send_text(text)
            assert await client.receive() == INVALID
            assert await ask(client, "x" * 2000)
            client.leave()

    @pytest.mark.asyncio
    async def test_a_client_that_vanishes_stops_the_answer(self, example: Example):
        stopped_after = []

        class LongAnswerService:
            async def stream_answer(self, question: str):
                pieces = 0
                try:
                    while pieces < 100:
                        pieces += 1
                        yield "piece"
                        client.connection_lost = True
                finally:
                    stopped_after.append(pieces)

        example.container.streaming_chat_service.override(
            providers.Factory(LongAnswerService)
        )
        with capture_logs() as logs:
            async with example.connect() as client:
                await client.log_in()
                client.send(type="question", text="hello")

        assert stopped_after == [2]  # sending the second piece failed
        assert [(log["event"], log["by"], log["code"]) for log in logs] == [
            ("streaming_chat_closed", "client", 1006)
        ]


class TestAuthentication:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "text",
        [
            '{"type": "auth", "accessToken": "forged"}',
            '{"type": "auth"}',
            json.dumps({"type": "question", "text": "hi", "accessToken": TOKEN}),
            "not json",
        ],
    )
    async def test_the_first_message_must_be_a_valid_token(
        self, example: Example, text: str
    ):
        async with example.connect() as client:
            client.send_text(text)
            assert await client.receive() == UNAUTHORIZED

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "failure",
        [TokenExpiredException(), InvalidTokenException()],
        ids=["token expired", "user deleted"],
    )
    async def test_the_user_is_checked_again_for_every_question(
        self, example: Example, failure: Exception
    ):
        async with example.connect() as client:
            await client.log_in()
            await ask(client, "first")
            example.auth.failure = failure
            client.send(type="question", text="second")
            assert await client.receive() == UNAUTHORIZED

    @pytest.mark.asyncio
    async def test_a_failed_lookup_is_not_reported_as_a_bad_token(
        self, example: Example
    ):
        example.auth.failure = BaseCustomException(
            status_code=500, message="db down", error_code="DB_INTERNAL_ERROR"
        )
        async with example.connect() as client:
            client.send(type="auth", accessToken=TOKEN)
            assert await client.receive() == Closed(1011, "INTERNAL_ERROR")


class TestOrigin:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("allowed", "origin", "accepted"),
        [
            (["https://app.example"], "https://app.example", True),
            (["https://app.example"], "https://evil.example", False),
            (["https://app.example"], "https://app.example.evil.example", False),
            (["https://app.example"], "null", False),
            (["https://app.example"], None, True),
            (["*"], "https://evil.example", True),
            (["*"], None, True),
            ([], "https://app.example", False),
            ([], None, True),
        ],
    )
    async def test_a_browser_connects_only_from_an_allowed_origin(
        self,
        example: Example,
        allowed: list[str],
        origin: str | None,
        accepted: bool,
    ):
        example.container.allowed_origins.override(providers.Object(allowed))
        async with example.handshake(origin) as client:
            client.leave()
        first = client.from_app.get_nowait()["type"]
        # A close before the accept is what a server turns into HTTP 403.
        assert first == ("websocket.accept" if accepted else "websocket.close")

    def test_the_origins_are_those_of_the_cors_setting(self):
        from examples.streaming_chat.infrastructure.di.streaming_chat_container import (
            StreamingChatContainer,
        )
        from src._core.config import settings

        container: Any = StreamingChatContainer()
        assert container.allowed_origins() == settings.allow_origins


class TestLimits:
    def test_the_defaults_are_the_documented_ones(self):
        assert ConnectionLimits() == ConnectionLimits(
            auth_seconds=5,
            idle_seconds=60,
            connection_seconds=600,
            message_bytes=16_384,
            messages=20,
        )

    @pytest.mark.asyncio
    async def test_a_client_that_sends_no_token_is_closed(self, example: Example):
        example.set_limits(auth_seconds=0)
        async with example.connect() as client:
            assert await client.receive() == Closed(1008, "AUTH_TIMEOUT")

    @pytest.mark.asyncio
    async def test_an_idle_client_is_closed(self, example: Example):
        example.set_limits(idle_seconds=0)
        async with example.connect() as client:
            await client.log_in()
            assert await client.receive() == Closed(1008, "IDLE_TIMEOUT")

    @pytest.mark.asyncio
    async def test_a_connection_ends_when_its_time_is_up(self, example: Example):
        example.set_limits(connection_seconds=0)
        async with example.connect() as client:
            assert await client.receive() == Closed(1008, "CONNECTION_TIMEOUT")

    @pytest.mark.asyncio
    async def test_a_timeout_inside_the_service_is_an_error_not_a_limit(
        self, example: Example
    ):
        class SlowService:
            async def stream_answer(self, question: str):
                raise TimeoutError
                yield

        example.container.streaming_chat_service.override(
            providers.Factory(SlowService)
        )
        async with example.connect() as client:
            await client.log_in()
            client.send(type="question", text="hello")
            assert await client.receive() == Closed(1011, "INTERNAL_ERROR")

    @pytest.mark.asyncio
    async def test_invalid_messages_count_towards_the_message_limit(
        self, example: Example
    ):
        example.set_limits(messages=3)
        async with example.connect() as client:
            await client.log_in()
            await ask(client, "one")
            client.send_text("two")
            assert await client.receive() == INVALID
            await ask(client, "three")
            assert await client.receive() == Closed(1008, "MESSAGE_LIMIT")

    @pytest.mark.asyncio
    async def test_the_message_limit_counts_bytes(self, example: Example):
        example.set_limits(message_bytes=100)
        async with example.connect() as client:
            await client.log_in()
            client.send_text("가" * 33)  # 99 bytes
            assert await client.receive() == INVALID
            client.send_text("가" * 34)
            assert await client.receive() == Closed(1009, "MESSAGE_TOO_BIG")

    @pytest.mark.asyncio
    async def test_a_binary_message_is_refused(self, example: Example):
        async with example.connect() as client:
            client.to_app.put_nowait({"type": "websocket.receive", "bytes": b"{}"})
            assert await client.receive() == Closed(1003, "TEXT_ONLY")


class TestErrors:
    @pytest.mark.asyncio
    async def test_an_error_reaches_neither_the_client_nor_the_log_with_its_text(
        self, example: Example
    ):
        class BrokenService:
            async def stream_answer(self, question: str):
                yield "piece"
                raise RuntimeError(f"cannot answer {question}")

        example.container.streaming_chat_service.override(
            providers.Factory(BrokenService)
        )
        with capture_logs() as logs:
            async with example.connect() as client:
                await client.log_in()
                client.send(type="question", text="PRIVATE")
                await client.receive()
                assert await client.receive() == Closed(1011, "INTERNAL_ERROR")

        failed, closed = logs
        assert failed["event"] == "streaming_chat_failed"
        assert failed["exception_type"] == "RuntimeError"
        assert (closed["by"], closed["reason"]) == ("server", "INTERNAL_ERROR")
        assert "PRIVATE" not in str(logs)
        assert TOKEN not in str(logs)

    @pytest.mark.asyncio
    async def test_an_unreadable_message_is_not_logged(self, example: Example):
        # The text of a pydantic error repeats the input.
        with capture_logs() as logs:
            async with example.connect() as client:
                client.send(type="auth", accessToken=["PRIVATE"])
                assert await client.receive() == UNAUTHORIZED
            async with example.connect() as client:
                await client.log_in()
                client.send(type="question", text=["PRIVATE"])
                assert await client.receive() == INVALID
                client.leave()

        assert [log["event"] for log in logs] == ["streaming_chat_closed"] * 2
        assert "PRIVATE" not in str(logs)

    @pytest.mark.asyncio
    async def test_a_client_that_leaves_before_the_close_is_no_error(
        self, example: Example
    ):
        async with example.connect() as client:
            client.connection_lost = True
            client.send_text("not a token")
        assert client.from_app.empty()
