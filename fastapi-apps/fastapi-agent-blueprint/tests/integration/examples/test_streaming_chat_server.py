"""The streaming chat example on a real server, with a real client.

The unit tests speak ASGI. What only a server shows is here: the handshake, the login
of the SSE endpoint, a lost connection, the shutdown, and what reaches the server's log.
"""

from __future__ import annotations

import asyncio
import json
import re
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest

from .test_copyflow_smoke import CASES, _build_shadow, _smoke_env

pytest.importorskip("websockets", reason="comes with the `admin` extra")

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

_JWT_SECRET = "streaming-chat-test-secret-0123456789"  # noqa: S105
_ORIGIN = "https://app.example"
# What stg and prod need on top of the settings below.
_STRICT = {"ADMIN_JWT_SECRET_KEY": "streaming-chat-test-admin-0123456789"}
# A test that waits this long has failed. No passing test waits for it.
_GUARD_SECONDS = 30
# About 50 seconds of answer. The tests end the connection right after it began.
_LONG_QUESTION = "w " * 1000

# The port is bound here and reported, so no other process can take it.
_SERVER = """
import socket, uvicorn
from src._apps.server.app import app

listener = socket.create_server(("127.0.0.1", 0))
print("PORT", listener.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_config=None)).run(sockets=[listener])
"""


@dataclass
class ExampleServer:
    process: subprocess.Popen[bytes]
    log_path: Path
    database: Path
    port: int = 0
    tokens: list[str] = field(default_factory=list)

    @property
    def log(self) -> str:
        return self.log_path.read_text()

    def wait_until[T](self, check: Callable[[], T | None]) -> T:
        deadline = time.monotonic() + _GUARD_SECONDS
        while time.monotonic() < deadline:
            if result := check():
                return result
            time.sleep(0.02)
        raise AssertionError(f"timed out; server log:\n{self.log}")

    def register(self) -> str:
        """Create a user and return the access token."""
        name = f"user{uuid4().hex[:8]}"
        request = urllib.request.Request(  # noqa: S310
            f"http://127.0.0.1:{self.port}/v1/auth/register",
            data=json.dumps(
                {
                    "username": name,
                    "fullName": "Test User",
                    "email": f"{name}@example.com",
                    "password": "Streaming-chat-1",
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=_GUARD_SECONDS) as response:  # noqa: S310
            token = json.load(response)["data"]["accessToken"]
        self.tokens.append(token)
        return token

    def connect(self, **options: Any) -> connect:
        url = f"ws://127.0.0.1:{self.port}/v1/streaming-chat/ws"
        return connect(url, open_timeout=_GUARD_SECONDS, **options)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def ask(self, text: str, token: str | None) -> httpx.Response:
        """Ask over SSE and wait for the whole answer."""
        return httpx.post(
            f"{self.url}/v1/streaming-chat/answers",
            json={"text": text},
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=_GUARD_SECONDS,
        )

    def records(self, event: str) -> list[dict[str, Any]]:
        records = [
            json.loads(line) for line in self.log.splitlines() if line.startswith("{")
        ]
        return [r for r in records if r["event"] == event]

    def closed_records(self) -> list[dict[str, Any]]:
        return self.records("streaming_chat_closed")

    def answer_records(self) -> list[dict[str, Any]]:
        """The access log of the SSE endpoint, written when a response has ended."""
        return [
            r
            for r in self.records("http_request")
            if r["http_path"] == "/v1/streaming-chat/answers"
        ]


@contextmanager
def _serve(
    tmp_path: Path,
    *,
    environment: dict[str, str] | None = None,
    service: str | None = None,
) -> Iterator[ExampleServer]:
    """``service`` replaces the source of the answer service."""
    case = next(case for case in CASES if case.id == "streaming_chat")
    _build_shadow(tmp_path, case)
    if service is not None:
        services = tmp_path / "src/streaming_chat/domain/services"
        (services / "streaming_chat_service.py").write_text(service)
    log_path = tmp_path / "server.log"
    server_environment = _smoke_env(tmp_path, case) | {
        "LOG_LEVEL": "INFO",
        "LOG_JSON_FORMAT": "true",
        "DATABASE_ECHO": "false",
        "ALLOW_ORIGINS": json.dumps([_ORIGIN]),
        "JWT_SECRET_KEY": _JWT_SECRET,
        **(environment or {}),
    }
    with log_path.open("wb") as log:
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", _SERVER],
            cwd=tmp_path,
            env=server_environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    server = ExampleServer(process, log_path, tmp_path / "smoke.db")

    def reported_port() -> int | None:
        assert process.poll() is None, server.log
        match = re.search(r"^PORT (\d+)$", server.log, re.MULTILINE)
        return int(match[1]) if match else None

    try:
        server.port = server.wait_until(reported_port)
        yield server
    finally:
        process.kill()
        process.wait()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ExampleServer]:
    with _serve(tmp_path_factory.mktemp("streaming_chat")) as server:
        yield server


async def _receive(client: ClientConnection) -> dict[str, Any]:
    return json.loads(await asyncio.wait_for(client.recv(), _GUARD_SECONDS))


async def _log_in(client: ClientConnection, token: str) -> None:
    await client.send(json.dumps({"type": "auth", "accessToken": token}))
    assert await _receive(client) == {"type": "ready"}


async def _ask(client: ClientConnection, text: str) -> dict[str, Any]:
    """Return the first piece of the answer."""
    await client.send(json.dumps({"type": "question", "text": text}))
    return await _receive(client)


async def _closed(client: ClientConnection) -> tuple[int, str]:
    """Read until the server closes; return its code and reason."""
    try:
        while True:
            await _receive(client)
    except ConnectionClosed as exc:
        assert exc.rcvd is not None, "the connection was lost, not closed"
        return exc.rcvd.code, exc.rcvd.reason


@pytest.mark.asyncio
async def test_a_conversation_leaves_one_record_without_its_content(
    server: ExampleServer,
):
    token = server.register()
    before = len(server.closed_records())
    async with server.connect() as client:
        await _log_in(client, token)
        answer = [await _ask(client, "PRIVATE-QUESTION")]
        while answer[-1] != {"type": "answer_done"}:
            answer.append(await _receive(client))
    assert "PRIVATE-QUESTION " in [piece.get("text") for piece in answer]

    record = server.wait_until(lambda: server.closed_records()[before:])[0]
    subject = jwt.decode(token, options={"verify_signature": False})["sub"]
    assert (record["by"], record["code"]) == ("client", 1000)
    assert record["user_id"] == subject
    assert record["request_id"]
    assert "PRIVATE-QUESTION" not in server.log
    assert token not in server.log


@pytest.mark.asyncio
async def test_an_unreadable_message_does_not_reach_the_log(server: ExampleServer):
    before = len(server.closed_records())
    async with server.connect() as client:
        await client.send(json.dumps({"type": "auth", "accessToken": ["PRIVATE-A"]}))
        assert await _closed(client) == (1008, "UNAUTHORIZED")
    async with server.connect() as client:
        await _log_in(client, server.register())
        await client.send(json.dumps({"type": "question", "text": ["PRIVATE-B"]}))
        assert await _receive(client) == {"type": "error", "code": "INVALID_MESSAGE"}

    server.wait_until(lambda: len(server.closed_records()) == before + 2)
    assert "PRIVATE-A" not in server.log
    assert "PRIVATE-B" not in server.log


@pytest.mark.asyncio
async def test_a_lost_connection_ends_the_answer(server: ExampleServer):
    before = len(server.closed_records())
    async with server.connect() as client:
        await _log_in(client, server.register())
        assert await _ask(client, _LONG_QUESTION) == {
            "type": "answer_delta",
            "text": "You ",
        }
        client.transport.abort()  # no close message

    record = server.wait_until(lambda: server.closed_records()[before:])[0]
    assert (record["by"], record["code"]) == ("client", 1006)
    assert "Traceback" not in server.log


@pytest.mark.asyncio
async def test_a_deleted_user_gets_no_further_answer(server: ExampleServer):
    token = server.register()
    user_id = jwt.decode(token, options={"verify_signature": False})["sub"]
    async with server.connect() as client:
        await _log_in(client, token)
        with sqlite3.connect(server.database) as database:
            database.execute("DELETE FROM refresh_token WHERE user_id = ?", (user_id,))
            database.execute('DELETE FROM "user" WHERE id = ?', (user_id,))
        await client.send(json.dumps({"type": "question", "text": "still there?"}))
        assert await _closed(client) == (1008, "UNAUTHORIZED")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "secret"),
    [
        ({"exp": datetime.now(UTC) - timedelta(hours=1)}, _JWT_SECRET),
        ({"type": "refresh"}, _JWT_SECRET),
        ({}, "another-secret-another-secret-another"),
    ],
    ids=["expired", "refresh token", "forged"],
)
async def test_only_a_valid_access_token_is_accepted(
    server: ExampleServer, changes: dict[str, Any], secret: str
):
    claims = jwt.decode(server.register(), options={"verify_signature": False})
    token = jwt.encode(claims | changes, secret, algorithm="HS256")
    async with server.connect() as client:
        await client.send(json.dumps({"type": "auth", "accessToken": token}))
        assert await _closed(client) == (1008, "UNAUTHORIZED")


@pytest.mark.asyncio
async def test_a_foreign_origin_is_refused_before_the_connection_opens(
    server: ExampleServer,
):
    async with server.connect(origin=_ORIGIN) as client:
        await _log_in(client, server.register())
    with pytest.raises(InvalidStatus) as refused:
        async with server.connect(origin="https://evil.example"):
            pass
    assert refused.value.response.status_code == 403


@pytest.mark.asyncio
async def test_a_shutdown_closes_idle_and_answering_connections(tmp_path: Path):
    with _serve(tmp_path) as server:
        async with server.connect() as idle, server.connect() as answering:
            token = server.register()
            await _log_in(idle, token)
            await _log_in(answering, token)
            await _ask(answering, _LONG_QUESTION)

            server.process.send_signal(signal.SIGTERM)

            assert (await _closed(idle))[0] == 1012
            assert (await _closed(answering))[0] == 1012
        # It would take longer than this if it waited for the answer to end.
        server.process.wait(_GUARD_SECONDS)
        assert "Traceback" not in server.log
        assert len(server.closed_records()) == 2


def _events(response: httpx.Response) -> list[dict[str, Any]]:
    chunks = response.text.split("\n\n")
    assert chunks.pop() == ""
    return [json.loads(chunk.removeprefix("data: ")) for chunk in chunks]


def test_an_answer_over_sse_leaves_one_record_without_its_content(
    server: ExampleServer,
):
    token = server.register()
    before = len(server.answer_records())
    response = server.ask("PRIVATE-SSE", token)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert _events(response) == [
        {"type": "answer_delta", "text": "You "},
        {"type": "answer_delta", "text": "asked: "},
        {"type": "answer_delta", "text": "PRIVATE-SSE "},
        {"type": "answer_done"},
    ]
    record = server.wait_until(lambda: server.answer_records()[before:])[0]
    subject = jwt.decode(token, options={"verify_signature": False})["sub"]
    assert (record["status_code"], record["user_id"]) == (200, subject)
    assert record["request_id"] == response.headers["x-request-id"]
    assert "PRIVATE-SSE" not in server.log
    assert token not in server.log


@pytest.mark.parametrize(
    ("changes", "secret"),
    [
        (None, _JWT_SECRET),
        ({"exp": datetime.now(UTC) - timedelta(hours=1)}, _JWT_SECRET),
        ({"type": "refresh"}, _JWT_SECRET),
        ({}, "another-secret-another-secret-another"),
    ],
    ids=["no token", "expired", "refresh token", "forged"],
)
def test_an_answer_over_sse_needs_a_valid_access_token(
    server: ExampleServer, changes: dict[str, Any] | None, secret: str
):
    token = None
    if changes is not None:
        claims = jwt.decode(server.register(), options={"verify_signature": False})
        token = jwt.encode(claims | changes, secret, algorithm="HS256")
    response = server.ask("PRIVATE-REFUSED", token)
    assert response.status_code == 401
    assert response.json()["success"] is False
    assert "PRIVATE-REFUSED" not in response.text + server.log


@pytest.mark.parametrize("text", ["", ["PRIVATE-INVALID"], "PRIVATE-INVALID" * 200])
def test_an_unreadable_question_over_sse_is_not_repeated(
    server: ExampleServer, text: Any
):
    response = server.ask(text, server.register())
    assert response.status_code == 422
    assert "PRIVATE-INVALID" not in response.text + server.log


def test_a_client_that_leaves_ends_the_answer_over_sse(server: ExampleServer):
    before = len(server.answer_records())
    with httpx.stream(
        "POST",
        f"{server.url}/v1/streaming-chat/answers",
        json={"text": _LONG_QUESTION},
        headers={"Authorization": f"Bearer {server.register()}"},
        timeout=_GUARD_SECONDS,
    ) as response:
        assert (
            next(response.iter_lines()) == 'data: {"type":"answer_delta","text":"You "}'
        )

    # The record comes with the end of the answer, which would take 50 seconds.
    server.wait_until(lambda: server.answer_records()[before:])
    assert "Traceback" not in server.log


_FAILING_SERVICE = """
from src._core.exceptions.base_exception import BaseCustomException


class StreamingChatService:
    def __init__(self, piece_delay_seconds):
        pass

    async def stream_answer(self, question):
        kind, _, when = question.partition(" ")[0].partition("-")
        if when == "halfway":
            yield "piece"
        if kind == "curated":
            raise BaseCustomException(
                status_code=503, message=question, error_code="LLM_UNAVAILABLE"
            )
        raise RuntimeError(f"cannot answer {question}")
        yield
"""


@pytest.mark.asyncio
async def test_a_failed_answer_leaks_nothing(tmp_path: Path):
    """Neither over SSE nor over the WebSocket, in no response, log or alert."""
    with _serve(tmp_path, service=_FAILING_SERVICE) as server:
        token = server.register()
        kinds = ["error-first", "error-halfway", "curated-first", "curated-halfway"]
        for kind in kinds:
            response = server.ask(f"{kind} PRIVATE", token)
            assert response.status_code == 200
            assert _events(response)[-1] == {
                "type": "answer_failed",
                "code": "INTERNAL_ERROR",
            }
            assert "PRIVATE" not in response.text
            async with server.connect() as client:
                await _log_in(client, token)
                question = {"type": "question", "text": f"{kind} PRIVATE"}
                await client.send(json.dumps(question))
                assert await _closed(client) == (1011, "INTERNAL_ERROR")

        server.wait_until(lambda: len(server.closed_records()) == len(kinds))
        server.wait_until(lambda: len(server.answer_records()) == len(kinds))
        failed = server.records("streaming_chat_answer_failed")
        assert [record["exception_type"] for record in failed] == [
            "RuntimeError",
            "RuntimeError",
            "BaseCustomException",
            "BaseCustomException",
        ]
        # Without a webhook, the notifier writes what it would have sent to the log.
        assert "notification_suppressed" not in server.log
        assert "PRIVATE" not in server.log
        assert token not in server.log
        assert "Traceback" not in server.log


def _address(document: dict[str, Any], channel_name: str) -> str:
    """The full address of a channel, put together as a reader of the page would."""
    channel = document["channels"][channel_name]
    (reference,) = channel["servers"]
    server = document["servers"][reference["$ref"].rpartition("/")[2]]
    root = f"{server['protocol']}://{server['host']}{server['pathname']}"
    return root + channel["address"]


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/api"], ids=["direct", "root path"])
async def test_the_documented_addresses_work(server: ExampleServer, prefix: str):
    page = httpx.get(f"{server.url}{prefix}/asyncapi")
    assert page.status_code == 200
    assert 'url: "asyncapi.json"' in page.text
    document = httpx.get(f"{server.url}{prefix}/asyncapi.json").json()
    token = server.register()

    # With /api, as OpenAPI says it. A proxy may forward nothing else.
    host = f"127.0.0.1:{server.port}"
    sse = _address(document, "answers")
    assert sse == f"http://{host}/api/v1/streaming-chat/answers"
    response = httpx.post(
        sse,
        json={"text": "hello"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=_GUARD_SECONDS,
    )
    assert _events(response)[-1] == {"type": "answer_done"}

    websocket = _address(document, "chat")
    assert websocket == f"ws://{host}/api/v1/streaming-chat/ws"
    async with connect(websocket, open_timeout=_GUARD_SECONDS) as client:
        await _log_in(client, token)


def test_openapi_describes_the_errors_as_json(server: ExampleServer):
    document = httpx.get(f"{server.url}/openapi.json").json()
    operation = document["paths"]["/v1/streaming-chat/answers"]["post"]
    content = {
        status: list(response["content"])
        for status, response in operation["responses"].items()
    }
    assert content.pop("200") == ["text/event-stream"]
    assert {"401", "422"} <= content.keys()
    assert all(types == ["application/json"] for types in content.values()), content

    refused, invalid = server.ask("hello", None), server.ask("", server.register())
    assert (refused.status_code, invalid.status_code) == (401, 422)
    for response in (refused, invalid):
        assert response.headers["content-type"] == "application/json"


@pytest.mark.parametrize("env", ["stg", "prod"])
def test_the_asyncapi_page_is_closed_where_docs_is_closed(tmp_path: Path, env: str):
    with _serve(tmp_path, environment=_STRICT | {"ENV": env}) as server:
        for path in ("/asyncapi", "/asyncapi.json", "/docs", "/openapi.json"):
            for prefix in ("", "/api"):
                response = httpx.get(f"{server.url}{prefix}{path}")
                assert response.status_code == 404, path
        # The example itself runs: its endpoint asks for a token.
        assert server.ask("hello", None).status_code == 401
