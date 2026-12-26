from __future__ import annotations

from src._core.infrastructure.mcp.tool_registry import McpToolResult


class ClassifyTextResult(McpToolResult):
    category: str
    confidence: float
    reasoning: str
