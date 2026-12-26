from __future__ import annotations

from src._core.infrastructure.mcp.tool_registry import McpToolRegistry
from src.classification.infrastructure.di.classification_container import (
    ClassificationContainer,
)
from src.classification.interface.mcp.tools.classification_tools import (
    register_classification_tools,
)


def bootstrap_classification_domain(
    registry: McpToolRegistry, classification_container: ClassificationContainer
) -> None:
    register_classification_tools(
        registry=registry, classification_container=classification_container
    )
