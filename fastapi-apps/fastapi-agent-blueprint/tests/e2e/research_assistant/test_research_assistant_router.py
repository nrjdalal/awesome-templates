from __future__ import annotations

import importlib.util
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src._apps.server.app import app
from src._apps.server.testing import override_current_user, reset_current_user_override
from src.ai_usage.infrastructure.database.models.ai_usage_model import AiUsageModel
from src.research_assistant.infrastructure.di import research_assistant_container
from src.research_assistant.infrastructure.workflow.unavailable_research_workflow import (
    UnavailableResearchWorkflow,
)
from tests.factories.user_factory import make_user_dto

_URL = "/v1/research-assistant/ask"
_needs_pydantic_ai = pytest.mark.skipif(
    importlib.util.find_spec("pydantic_ai") is None,
    reason="pydantic-ai not installed",
)


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost")


@pytest_asyncio.fixture(autouse=True)
async def _authenticated_user_override():
    override_current_user(app, make_user_dto())
    try:
        yield
    finally:
        reset_current_user_override(app)


async def test_ask_requires_a_bearer_token() -> None:
    reset_current_user_override(app)
    async with _client() as client:
        response = await client.post(_URL, json={"question": "How?"})
    assert response.status_code == 401
    assert response.json()["errorCode"] == "UNAUTHORIZED"


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "x" * 2001}])
async def test_ask_rejects_a_missing_empty_or_oversized_question(body: dict) -> None:
    async with _client() as client:
        response = await client.post(_URL, json=body)
    assert response.status_code == 422


async def test_ask_without_the_extra_returns_a_generic_503() -> None:
    research = app.state.container.research_assistant_container()
    research.workflow.override(UnavailableResearchWorkflow())
    try:
        async with _client() as client:
            response = await client.post(_URL, json={"question": "How?"})
    finally:
        research.workflow.reset_override()

    assert response.status_code == 503
    assert response.json() == {
        "success": False,
        "message": "The research assistant is not available on this server.",
        "errorCode": "RESEARCH_WORKFLOW_UNAVAILABLE",
        "errorDetails": None,
    }


@_needs_pydantic_ai
async def test_ask_retrieves_an_uploaded_document_and_links_the_ledger_rows(
    test_db,
) -> None:
    title = f"Kraken manual {uuid4().hex[:8]}"
    request_id = uuid4().hex
    async with _client() as client:
        created = await client.post(
            "/v1/docs/documents",
            json={"title": title, "content": "Feed the zorblax kraken at dawn."},
        )
        assert created.status_code == 200, created.text
        response = await client.post(
            _URL,
            json={"question": "zorblax kraken dawn"},
            headers={"X-Request-ID": request_id},
        )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["citations"][0]["sourceTitle"] == title
    assert data["retrievedCount"] >= 1

    async with test_db.session() as session:
        rows = (
            await session.execute(
                select(AiUsageModel).where(AiUsageModel.request_id == request_id)
            )
        ).scalars()
        by_agent = {row.agent_name: row for row in rows}

    root = by_agent.pop("research_assistant")
    assert root.parent_call_id is None
    assert set(by_agent) == {"classification", "docs_answer", "research_summary"}
    assert {row.parent_call_id for row in by_agent.values()} == {root.call_id}
