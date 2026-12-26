"""A client that speaks ASGI to the example, without a server or a thread.

Everything runs in one event loop, so no test depends on timing: a limit under
test is set to zero and expires at once, all others are far away.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from dependency_injector import containers, providers
from fastapi import FastAPI
from starlette.types import Message

from examples.streaming_chat.domain.services.streaming_chat_service import (
    StreamingChatService,
)
from examples.streaming_chat.domain.value_objects.answer_limits import AnswerLimits
from examples.streaming_chat.domain.value_objects.connection_limits import (
    ConnectionLimits,
)
from examples.streaming_chat.infrastructure.di.streaming_chat_container import (
    StreamingChatContainer,
)
from examples.streaming_chat.interface.server.bootstrap.streaming_chat_bootstrap import (
    bootstrap_streaming_chat_domain,
)
from src.auth.domain.exceptions.auth_exceptions import InvalidTokenException
from src.auth.interface.server.dependencies.auth_dependencies import get_current_user

TOKEN = "the-access-token"  # noqa: S105
# A test that waits this long has failed. No passing test waits for it.
_GUARD_SECONDS = 30
_FAR_AWAY = 3600


class FakeAuthUseCase:
    """``failure`` makes the next checks fail, as an expiry or a deletion would."""

    def __init__(self) -> None:
        self.failure: Exception | None = None

    async def get_current_user(self, token: str) -> Any:
        if self.failure:
            raise self.failure
        if token != TOKEN:
            raise InvalidTokenException()
        return SimpleNamespace(id=7)


@dataclass(frozen=True)
class Closed:
    code: int
    reason: str


class AsgiClient:
    def __init__(self) -> None:
        self.to_app: asyncio.Queue[Message] = asyncio.Queue()
        self.from_app: asyncio.Queue[Message] = asyncio.Queue()
        self.connection_lost = False

    async def send_event(self, message: Message) -> None:
        if self.connection_lost:
            raise OSError("connection lost")
        await self.from_app.put(message)

    def send_text(self, text: str) -> None:
        self.to_app.put_nowait({"type": "websocket.receive", "text": text})

    def send(self, **message: Any) -> None:
        self.send_text(json.dumps(message))

    def leave(self, code: int = 1000) -> None:
        self.to_app.put_nowait({"type": "websocket.disconnect", "code": code})

    async def receive(self) -> dict[str, Any] | Closed:
        event = await asyncio.wait_for(self.from_app.get(), _GUARD_SECONDS)
        if event["type"] == "websocket.close":
            return Closed(event["code"], event["reason"])
        assert event["type"] == "websocket.send", event
        return json.loads(event["text"])

    async def log_in(self) -> None:
        self.send(type="auth", accessToken=TOKEN)
        assert await self.receive() == {"type": "ready"}


class AnswerRequestClient:
    """One SSE request. ``events`` fills while the answer is made."""

    def __init__(self, text: str) -> None:
        self.to_app: asyncio.Queue[Message] = asyncio.Queue()
        self.status = 0
        self.headers: dict[str, str] = {}
        self.events: list[dict[str, Any]] = []
        self._first_event = asyncio.Event()
        self.complete = False
        self.body = json.dumps({"text": text}).encode()
        self.to_app.put_nowait({"type": "http.request", "body": self.body})

    async def send_event(self, message: Message) -> None:
        # A client that reads slowly: the app is suspended here, as on a server.
        for _ in range(3):
            await asyncio.sleep(0)
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.headers = {k.decode(): v.decode() for k, v in message["headers"]}
            return
        if chunk := message["body"].decode():
            assert chunk.startswith("data: ") and chunk.endswith("\n\n"), chunk
            assert chunk.count("\n") == 2, chunk
            self.events.append(json.loads(chunk.removeprefix("data: ")))
            self._first_event.set()
        self.complete = not message["more_body"]

    async def receive_first_event(self) -> None:
        await asyncio.wait_for(self._first_event.wait(), _GUARD_SECONDS)

    def leave(self) -> None:
        self.to_app.put_nowait({"type": "http.disconnect"})


@dataclass
class Example:
    app: FastAPI
    container: Any
    auth: FakeAuthUseCase

    def set_limits(self, **limits: float) -> None:
        values: dict[str, Any] = {
            "auth_seconds": _FAR_AWAY,
            "idle_seconds": _FAR_AWAY,
            "connection_seconds": _FAR_AWAY,
            **limits,
        }
        self.container.connection_limits.override(
            providers.Object(ConnectionLimits(**values))
        )

    def set_answer_seconds(self, seconds: float) -> None:
        self.container.answer_limits.override(
            providers.Object(AnswerLimits(answer_seconds=seconds))
        )

    @asynccontextmanager
    async def request_answer(self, text: str) -> AsyncIterator[AnswerRequestClient]:
        """Leaving the block waits until the response has ended."""
        client = AnswerRequestClient(text)
        scope = {
            "type": "http",
            # What uvicorn says. Starlette then watches for a client that leaves.
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/v1/streaming-chat/answers",
            "raw_path": b"/v1/streaming-chat/answers",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        }
        endpoint = asyncio.create_task(
            self.app(scope, client.to_app.get, client.send_event)
        )
        try:
            yield client
            await asyncio.wait_for(endpoint, _GUARD_SECONDS)
        finally:
            endpoint.cancel()

    @asynccontextmanager
    async def handshake(self, origin: str | None = None) -> AsyncIterator[AsgiClient]:
        """Leaving the block waits until the endpoint has returned."""
        client = AsgiClient()
        client.to_app.put_nowait({"type": "websocket.connect"})
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "path": "/v1/streaming-chat/ws",
            "raw_path": b"/v1/streaming-chat/ws",
            "query_string": b"",
            "headers": [(b"origin", origin.encode())] if origin else [],
            "subprotocols": [],
        }
        endpoint = asyncio.create_task(
            self.app(scope, client.to_app.get, client.send_event)
        )
        try:
            yield client
            await asyncio.wait_for(endpoint, _GUARD_SECONDS)
        finally:
            endpoint.cancel()

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[AsgiClient]:
        async with self.handshake() as client:
            accepted = await asyncio.wait_for(client.from_app.get(), _GUARD_SECONDS)
            assert accepted["type"] == "websocket.accept"
            yield client


@pytest.fixture
def example():
    auth = FakeAuthUseCase()

    class AuthContainer(containers.DeclarativeContainer):
        auth_use_case = providers.Object(auth)

    container = StreamingChatContainer(auth_container=AuthContainer())
    container.allowed_origins.override(providers.Object(["https://app.example"]))
    container.streaming_chat_service.override(
        providers.Factory(StreamingChatService, piece_delay_seconds=0)
    )
    app = FastAPI()
    bootstrap_streaming_chat_domain(app, container)
    # The real login check of the SSE endpoint is covered on a real server.
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=7)
    example = Example(app, container, auth)
    example.set_limits()
    example.set_answer_seconds(_FAR_AWAY)
    yield example
    container.unwire()
