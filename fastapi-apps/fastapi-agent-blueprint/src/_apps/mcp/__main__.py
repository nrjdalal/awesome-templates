"""Run the MCP server: ``python -m src._apps.mcp [--stdio]``."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util

from src._core.config import settings


def main(*, stdio: bool = False) -> None:
    if not settings.mcp_enabled:
        raise SystemExit(
            "The MCP server is disabled. Set MCP_ENABLED=true to start it."
        )
    if importlib.util.find_spec("mcp") is None:
        raise SystemExit(
            "The MCP server needs the `mcp` extra. Install it with:\n"
            "  uv sync --extra mcp"
        )
    if stdio:
        _run_stdio()
    else:
        _run_http()


def _run_http() -> None:
    import uvicorn

    # ``log_config=None``: uvicorn's own dictConfig would replace the structlog
    # handlers that ``create_app`` installs.
    uvicorn.run(
        "src._apps.mcp.app:create_app",
        factory=True,
        host=settings.mcp_host,
        port=settings.mcp_port,
        log_config=None,
    )


def _run_stdio() -> None:
    # Nobody authenticates here: whoever starts the process is the configured user.
    if not settings.is_dev:
        raise SystemExit(f"MCP over stdio does not start in {settings.env!r}.")
    if settings.mcp_stdio_user_id is None:
        raise SystemExit(
            "MCP over stdio needs MCP_STDIO_USER_ID, the ID of the user it acts as."
        )

    from src._apps.mcp.stdio import serve_stdio

    asyncio.run(serve_stdio(settings.mcp_stdio_user_id))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m src._apps.mcp")
    parser.add_argument("--stdio", action="store_true")
    main(stdio=parser.parse_args().stdio)
