"""The one path every MCP tool call takes (#18, ADR 068).

The SDK validates declared arguments and withholds the text of unexpected
errors. This adds what it does not do: refuse undeclared arguments, pass on the
curated message of an expected error, bound the result, and write one log record
per call. No record holds arguments, results, tokens or the text of an exception,
which can repeat them: a database error quotes its SQL and bound values.
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from collections.abc import Callable, Coroutine
from typing import Any
from uuid import uuid4

import anyio
import structlog
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import CallToolResult, InputRequiredResult

from src._core.exceptions.base_exception import BaseCustomException
from src._core.infrastructure.llm.error_mapper import try_map_llm_error
from src._core.infrastructure.mcp.tool_registry import McpToolRegistry

MAX_RESULT_BYTES = 256 * 1024

_logger = structlog.stdlib.get_logger(__name__)


class McpToolServer(MCPServer):
    def __init__(
        self,
        *,
        name: str,
        version: str,
        registry: McpToolRegistry,
        current_user_id: Callable[[], str | None],
        token_verifier: TokenVerifier | None = None,
        auth: AuthSettings | None = None,
    ) -> None:
        super().__init__(
            name,
            version=version,
            tools=registry.tools,
            token_verifier=token_verifier,
            auth=auth,
            log_level=None,
        )
        self._parameters = {tool.name: tool.parameters for tool in registry.tools}
        self._current_user_id = current_user_id
        # It logs the message of every failed call and the full text of every
        # crash. ``mcp_tool_call`` and ``mcp_tool_failed`` cover both instead.
        logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.CRITICAL)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Context[Any, Any] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        user_id = self._current_user_id()
        # For what a tool writes by itself: guardrail records name the user, and the
        # AI usage ledger stores the request ID. stdio has no request, so each call
        # gets an ID of its own.
        request_id = structlog.contextvars.get_contextvars().get("request_id")
        with structlog.contextvars.bound_contextvars(
            user_id=user_id, request_id=request_id or uuid4().hex
        ):
            return await self._call_tool(name, arguments, context, user_id)

    async def _call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Context[Any, Any] | None,
        user_id: str | None,
    ) -> CallToolResult | InputRequiredResult:
        started = time.perf_counter()
        outcome = "cancelled"
        try:
            if user_id is None:
                raise ToolError("Authentication required")
            self._refuse_undeclared_arguments(name, arguments)
            result = await _cancelled_only_once(
                super().call_tool(name, arguments, context)
            )
            _refuse_oversized_result(name, result)
            outcome = "ok"
            return result
        except UnexpectedToolError as exc:
            cause = exc.__cause__ or exc
            expected = _expected_error(cause)
            if expected is None or expected.status_code >= 500:
                _logger.error(
                    "mcp_tool_failed",
                    tool=name,
                    error_code=expected.error_code if expected else None,
                    traceback=_traceback_without_messages(cause),
                )
            if expected is None:
                outcome = "error"
                raise
            outcome = "failed"
            raise ToolError(expected.message) from exc
        except ToolError:
            outcome = "refused"
            raise
        finally:
            _logger.info(
                "mcp_tool_call",
                # A client chooses the name it calls, so an unknown one is not
                # copied into the log.
                tool=name if name in self._parameters else None,
                user_id=user_id,
                outcome=outcome,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

    def _refuse_undeclared_arguments(
        self, name: str, arguments: dict[str, Any]
    ) -> None:
        parameters = self._parameters.get(name)
        if parameters is None:
            return  # the SDK answers for an unknown tool
        declared = parameters.get("properties", {})
        if any(argument not in declared for argument in arguments):
            allowed = ", ".join(sorted(declared)) or "none"
            raise ToolError(f"Undeclared argument. {name} accepts: {allowed}")


async def _cancelled_only_once[T](call: Coroutine[Any, Any, T]) -> T:
    """Run ``call``; when cancelled, let it clean up before going on.

    The SDK cancels through anyio, which cancels every further ``await`` too. A
    tool could then not close its database session, and the pool would drop the
    connection. A task of its own gets the cancellation once.

    The wait has no time limit: a tool that ignores its cancellation holds the
    request, and the shutdown of the process, until it returns.
    """
    task = asyncio.create_task(call)
    # Also when a second cancellation ends the wait: asyncio logs the text of an
    # exception that nobody has looked at.
    task.add_done_callback(_mark_exception_as_seen)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.wait([task])
        raise


def _mark_exception_as_seen(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


def _expected_error(cause: BaseException) -> BaseCustomException | None:
    """The curated error behind ``cause``, if its message may be sent.

    Same rule as the HTTP exception handlers: a ``BaseCustomException`` carries a
    message written for the caller, and a provider SDK error maps to one.
    """
    if isinstance(cause, BaseCustomException):
        return cause
    return try_map_llm_error(cause) if isinstance(cause, Exception) else None


def _traceback_without_messages(error: BaseException) -> str:
    """Type and code location of ``error`` and of each error it came from.

    Source lines are left out as well: they can spell out a query.
    """
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(f"{type(current).__module__}.{type(current).__qualname__}\n")
        parts.extend(
            f"  {frame.filename}:{frame.lineno} in {frame.name}\n"
            for frame in traceback.extract_tb(current.__traceback__)
        )
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return "".join(parts)


def _refuse_oversized_result(
    name: str, result: CallToolResult | InputRequiredResult
) -> None:
    if len(result.model_dump_json(by_alias=True).encode()) > MAX_RESULT_BYTES:
        raise ToolError(f"The result of {name} is too large. Ask for less at once.")
