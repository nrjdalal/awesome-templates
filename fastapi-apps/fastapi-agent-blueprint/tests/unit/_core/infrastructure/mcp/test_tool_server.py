"""The rules every MCP tool call passes through, whatever the transport (#18)."""

from __future__ import annotations

import asyncio
import gc
import json
import logging
from typing import Annotated, Any

import pytest
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy import text as sql
from structlog.contextvars import bound_contextvars, get_contextvars
from structlog.processors import format_exc_info
from structlog.testing import capture_logs

pytest.importorskip("mcp")

from mcp import Client
from mcp.types import CallToolResult, TextContent

from src._core.exceptions.base_exception import BaseCustomException
from src._core.infrastructure.mcp.tool_registry import (
    McpToolDeclarationError,
    McpToolRegistry,
    McpToolResult,
)
from src._core.infrastructure.mcp.tool_server import MAX_RESULT_BYTES, McpToolServer


class _Echo(McpToolResult):
    text: str


class _EchoAndMore(_Echo):
    password: str


class _Nested(McpToolResult):
    one: _Echo
    many: list[_Echo]


class _Identity(McpToolResult):
    user_id: str
    request_id: str


class _PlainModel(BaseModel):
    password: str


def _fail_a_query(value: str) -> None:
    with create_engine("sqlite://", echo=False).connect() as connection:
        connection.execute(
            sql("SELECT * FROM no_such_table WHERE v = :v"), {"v": value}
        )


def _registry() -> McpToolRegistry:
    registry = McpToolRegistry()

    @registry.tool(name="echo", description="Echo")
    async def echo(text: Annotated[str, Field(max_length=5)]) -> _Echo:
        return _Echo(text=text)

    @registry.tool(name="identity", description="What a tool finds bound")
    async def identity() -> _Identity:
        return _Identity.model_validate(get_contextvars())

    @registry.tool(name="missing", description="Expected 4xx")
    async def missing() -> _Echo:
        raise BaseCustomException(status_code=404, message="No such thing")

    @registry.tool(name="unavailable", description="Expected 5xx")
    async def unavailable() -> _Echo:
        raise BaseCustomException(
            status_code=503, message="Try later", error_code="DOWN"
        )

    @registry.tool(name="crash", description="Unexpected")
    async def crash() -> _Echo:
        raise RuntimeError("postgres://user:secret@host")

    @registry.tool(name="huge", description="Too large")
    async def huge() -> _Echo:
        return _Echo(text="x" * MAX_RESULT_BYTES)

    @registry.tool(name="subclass", description="Returns more than declared")
    async def subclass() -> _Echo:
        return _EchoAndMore(text="hi", password="hunter2")

    @registry.tool(name="nested", description="Returns more than declared, inside")
    async def nested() -> _Nested:
        more = _EchoAndMore(text="hi", password="hunter2")
        return _Nested(one=more, many=[more])

    @registry.tool(name="dict", description="Returns a dict with more fields")
    async def as_dict() -> _Nested:
        more = {"text": "hi", "password": "hunter2"}
        result: Any = {"one": more, "many": [more], "password": "hunter2"}
        return result

    @registry.tool(name="query_crash", description="A query fails")
    async def query_crash(value: str) -> _Echo:
        _fail_a_query(value)
        raise NotImplementedError

    @registry.tool(name="query_mapped", description="A query fails, curated")
    async def query_mapped(value: str) -> _Echo:
        try:
            _fail_a_query(value)
        except Exception as exc:
            raise BaseCustomException(
                status_code=500, message="Database error", error_code="DB"
            ) from exc
        raise NotImplementedError

    return registry


def _server(user_id: str | None = "7") -> McpToolServer:
    return McpToolServer(
        name="test",
        version="0",
        registry=_registry(),
        current_user_id=lambda: user_id,
    )


async def _call(
    name: str, arguments: dict | None = None, *, user_id: str | None = "7"
) -> tuple[bool | None, str, Any]:
    """Call through a real client; return (is_error, text, log records)."""
    async with Client(_server(user_id)) as client:
        await client.list_tools()
        # Rendered as in production, so that an exception shows its full text.
        with capture_logs(processors=[format_exc_info]) as logs:
            result = await client.call_tool(name, arguments or {})
    (content,) = result.content
    assert isinstance(content, TextContent)
    return result.is_error, content.text, logs


class TestCalls:
    async def test_a_valid_call_returns_the_declared_fields(self):
        is_error, text, logs = await _call("echo", {"text": "hi"})
        assert not is_error
        assert json.loads(text) == {"text": "hi"}
        (record,) = logs
        assert record["duration_ms"] >= 0
        assert {k: v for k, v in record.items() if k != "duration_ms"} == {
            "event": "mcp_tool_call",
            "log_level": "info",
            "tool": "echo",
            "user_id": "7",
            "outcome": "ok",
        }

    async def test_a_value_out_of_bounds_is_refused_without_repeating_it(self):
        is_error, text, logs = await _call("echo", {"text": "secret-value"})
        assert is_error
        assert "at most 5 characters" in text
        assert "secret-value" not in text + str(logs)
        assert logs[-1]["outcome"] == "refused"

    async def test_an_undeclared_argument_is_refused(self):
        is_error, text, logs = await _call("echo", {"text": "hi", "as_admin": True})
        assert is_error
        assert text == "Undeclared argument. echo accepts: text"
        assert "as_admin" not in str(logs)

    async def test_an_unknown_tool_name_is_not_logged(self):
        is_error, _, logs = await _call("no-such-tool")
        assert is_error
        assert logs[-1]["tool"] is None
        assert "no-such-tool" not in str(logs)

    @pytest.mark.parametrize("name", ["subclass", "nested", "dict"])
    async def test_an_undeclared_field_does_not_leave(self, name: str):
        async with Client(_server()) as client:
            result = await client.call_tool(name, {})
        assert not result.is_error
        assert result.structured_content is not None
        # The whole result: the text block is a second copy of the fields.
        sent = result.model_dump_json()
        assert "hi" in sent
        assert "password" not in sent
        assert "hunter2" not in sent

    async def test_no_caller_means_no_call(self):
        is_error, text, logs = await _call("echo", {"text": "hi"}, user_id=None)
        assert (is_error, text) == (True, "Authentication required")
        assert logs[-1]["outcome"] == "refused"


class TestIdentity:
    """Guardrail records and the usage ledger read these from the context."""

    async def test_a_call_without_a_request_gets_an_id_of_its_own(self):
        server = _server()
        first = await _identity(server)
        second = await _identity(server)
        assert first["user_id"] == second["user_id"] == "7"
        assert first["request_id"] and second["request_id"]
        assert first["request_id"] != second["request_id"]
        assert get_contextvars() == {}

    async def test_the_id_of_the_request_is_kept(self):
        with bound_contextvars(request_id="from-http"):
            assert (await _identity(_server()))["request_id"] == "from-http"


async def _identity(server: McpToolServer) -> dict[str, Any]:
    result = await server.call_tool("identity", {})
    assert isinstance(result, CallToolResult)
    assert result.structured_content is not None
    return result.structured_content


class TestFailures:
    async def test_an_expected_error_keeps_its_message(self):
        is_error, text, logs = await _call("missing")
        assert (is_error, text) == (True, "No such thing")
        assert [record["event"] for record in logs] == ["mcp_tool_call"]
        assert logs[0]["outcome"] == "failed"

    async def test_an_expected_server_error_is_also_logged(self):
        is_error, text, logs = await _call("unavailable")
        assert (is_error, text) == (True, "Try later")
        assert [record["event"] for record in logs] == [
            "mcp_tool_failed",
            "mcp_tool_call",
        ]
        assert logs[0]["error_code"] == "DOWN"

    async def test_an_unexpected_error_is_withheld(self):
        is_error, text, logs = await _call("crash")
        assert (is_error, text) == (True, "Error executing tool crash")
        assert logs[-1]["outcome"] == "error"

    @pytest.mark.parametrize(
        ("name", "code", "outcome"),
        [("query_crash", None, "error"), ("query_mapped", "DB", "failed")],
    )
    async def test_a_failed_query_is_logged_without_its_values(
        self,
        caplog: pytest.LogCaptureFixture,
        name: str,
        code: str | None,
        outcome: str,
    ):
        caplog.set_level(logging.DEBUG)
        # Echo off. An earlier test may have left this logger at INFO.
        caplog.set_level(logging.WARNING, logger="sqlalchemy.engine")
        _, text, logs = await _call(name, {"value": "secret-value"})

        written = str(logs) + caplog.text  # ours, and what the SDK writes
        for private in ("secret-value", "SELECT", "no_such_table"):
            assert private not in text + written

        failure, call = logs
        assert failure["event"] == "mcp_tool_failed"
        assert (failure["tool"], failure["error_code"]) == (name, code)
        assert "sqlalchemy.exc.OperationalError" in failure["traceback"]
        assert "in _fail_a_query" in failure["traceback"]
        assert call["outcome"] == outcome

    def test_only_the_sdk_logger_of_tool_calls_is_silenced(self):
        _server()
        for name in ("mcp", "mcp.server", "mcp.server.streamable_http_manager"):
            assert logging.getLogger(name).isEnabledFor(logging.WARNING)

    async def test_an_oversized_result_is_refused(self):
        is_error, text, _ = await _call("huge")
        assert is_error
        assert text == "The result of huge is too large. Ask for less at once."


async def test_a_second_cancellation_does_not_log_the_text_of_the_error(
    caplog: pytest.LogCaptureFixture,
):
    started, cancelled, clean = asyncio.Event(), asyncio.Event(), asyncio.Event()
    registry = McpToolRegistry()

    @registry.tool(name="slow", description="Fails while it cleans up")
    async def slow() -> _Echo:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
            await clean.wait()
            raise RuntimeError("secret-value")

    server = McpToolServer(
        name="test", version="0", registry=registry, current_user_id=lambda: "7"
    )
    call = asyncio.create_task(server.call_tool("slow", {}))
    await started.wait()
    call.cancel()
    await cancelled.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    del call
    clean.set()
    for _ in range(5):
        await asyncio.sleep(0)
    gc.collect()  # asyncio reports an unseen exception when the task is freed
    assert "secret-value" not in caplog.text


class TestDeclaration:
    def test_a_name_can_be_declared_once(self):
        registry = _registry()
        with pytest.raises(McpToolDeclarationError, match="twice"):

            @registry.tool(name="echo", description="Again")
            async def again() -> _Echo:
                raise NotImplementedError

    def test_a_result_must_declare_its_fields(self):
        # Any: the type checker refuses this too, and the check must not rely on it.
        registry: Any = McpToolRegistry()
        with pytest.raises(McpToolDeclarationError, match="McpToolResult"):

            @registry.tool(name="leaky", description="Returns a plain model")
            async def leaky() -> _PlainModel:
                raise NotImplementedError

    def test_the_published_schema_refuses_undeclared_arguments(self):
        for tool in _registry().tools:
            assert tool.parameters["additionalProperties"] is False
