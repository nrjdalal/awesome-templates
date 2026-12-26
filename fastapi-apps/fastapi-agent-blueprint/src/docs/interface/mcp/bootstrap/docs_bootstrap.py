from __future__ import annotations

from src._core.infrastructure.mcp.tool_registry import McpToolRegistry
from src.docs.infrastructure.di.docs_container import DocsContainer
from src.docs.interface.mcp.tools.docs_tools import register_docs_tools


def bootstrap_docs_domain(
    registry: McpToolRegistry, docs_container: DocsContainer
) -> None:
    register_docs_tools(registry=registry, docs_container=docs_container)
