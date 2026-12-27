"""The database can tell the MCP process's sessions from the server's (#519)."""

from src._apps.mcp.di.container import create_mcp_container
from src._core.infrastructure.di.core_container import CoreContainer


def _session_name(core) -> str:
    config = core.db_config(engine="postgresql", env="prod")
    return config.connect_args["server_settings"]["application_name"]


def test_mcp_sessions_are_named_mcp():
    assert _session_name(create_mcp_container().core_container) == "mcp"
    # Naming one container's sessions leaves the others alone.
    assert _session_name(CoreContainer()) == "server_api"
