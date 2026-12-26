"""ASGI entry point: ``uvicorn --factory src._apps.mcp.app:create_app``."""

from starlette.applications import Starlette

from src._apps.mcp.bootstrap import build_http_app, configure_process
from src._apps.mcp.di.container import create_mcp_container
from src._core.config import settings


class McpDisabledError(RuntimeError):
    """``MCP_ENABLED`` is not set."""


def create_app() -> Starlette:
    if not settings.mcp_enabled:
        raise McpDisabledError(
            "The MCP server is disabled. Set MCP_ENABLED=true to start it."
        )
    configure_process()
    container = create_mcp_container()
    app = build_http_app(container)
    app.state.container = container
    return app
