from __future__ import annotations

from datetime import datetime

from pydantic import Field

from src._core.infrastructure.mcp.tool_registry import McpToolResult


class DocumentSummary(McpToolResult):
    id: int
    title: str
    source: str | None
    created_at: datetime
    updated_at: datetime


class DocumentListResult(McpToolResult):
    documents: list[DocumentSummary]
    page: int
    total_pages: int
    total_documents: int


class DocumentContentResult(DocumentSummary):
    content: str = Field(description="Part of the content, starting at `offset`")
    offset: int
    content_length: int = Field(description="Characters in the whole content")
    next_offset: int | None = Field(
        description="Pass as `offset` to read on; null at the end"
    )
