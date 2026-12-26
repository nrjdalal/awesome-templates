"""MCP over stdin and stdout, for one client on a developer's machine (#18, ADR 068)."""

from __future__ import annotations

import contextlib
import sys

from src._apps.mcp.bootstrap import build_stdio_server, configure_process
from src._apps.mcp.di.container import create_mcp_container
from src._core.exceptions.base_exception import BaseCustomException


async def serve_stdio(user_id: int) -> None:
    # stdout carries the protocol and nothing else. The SDK keeps it clean while it
    # serves; until then this does, and the log handlers created here stay on stderr.
    with contextlib.redirect_stdout(sys.stderr):
        configure_process()
        container = create_mcp_container()
        server = build_stdio_server(container, user_id)
        database = container.core_container().database()
    try:
        with contextlib.redirect_stdout(sys.stderr):
            await require_user(container, user_id)
        await server.run_stdio_async()
    finally:
        # An open SQLite connection has a thread that keeps the process alive.
        await database.dispose()


async def require_user(container, user_id: int) -> None:
    """Stop at the start, not at the first call, when the ID is a mistake."""
    try:
        await (
            container.user_container()
            .user_service()
            .get_data_by_data_id(data_id=user_id)
        )
    except BaseCustomException as exc:
        if exc.status_code != 404:
            raise
        raise SystemExit(f"MCP_STDIO_USER_ID={user_id}: no such user.") from None
