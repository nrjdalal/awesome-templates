"""``classify_text`` accepts what ``POST /v1/classify`` accepts (#18)."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("mcp")

from src._core.infrastructure.mcp.tool_registry import McpToolRegistry
from src.classification.infrastructure.di.classification_container import (
    ClassificationContainer,
)
from src.classification.interface.mcp.tools.classification_tools import (
    register_classification_tools,
)
from src.classification.interface.server.schemas.classification_schema import (
    ClassifyRequest,
)


def test_the_bounds_are_those_of_the_rest_endpoint():
    registry = McpToolRegistry()
    register_classification_tools(registry, ClassificationContainer())
    (tool,) = registry.tools
    assert _bounds(tool.parameters) == _bounds(ClassifyRequest.model_json_schema())


def _bounds(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "required": schema["required"],
        **{
            name: {k: v for k, v in field.items() if k not in ("title", "description")}
            for name, field in schema["properties"].items()
        },
    }
