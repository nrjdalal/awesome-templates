from __future__ import annotations

from typing import Annotated

from pydantic import Field

from src._core.infrastructure.mcp.tool_registry import McpToolRegistry
from src.classification.infrastructure.di.classification_container import (
    ClassificationContainer,
)
from src.classification.interface.mcp.schemas.classification_mcp_schema import (
    ClassifyTextResult,
)

_Category = Annotated[str, Field(min_length=1, max_length=100)]


def register_classification_tools(
    registry: McpToolRegistry, classification_container: ClassificationContainer
) -> None:
    # Same access rule and bounds as POST /v1/classify.

    @registry.tool(
        name="classify_text",
        description=(
            "Classify a text, with a confidence from 0 to 1 and a short reasoning. "
            "Pass `categories` to choose between them. Each call uses the "
            "backend's own LLM, which may cost money."
        ),
    )
    async def classify_text(
        text: Annotated[str, Field(min_length=1, max_length=50_000)],
        categories: Annotated[list[_Category] | None, Field(max_length=50)] = None,
    ) -> ClassifyTextResult:
        result = await classification_container.classification_service().classify(
            text=text, categories=categories
        )
        return ClassifyTextResult(**result.model_dump())
