"""Research assistant domain independent bootstrap."""

from fastapi import FastAPI

from src.research_assistant.infrastructure.di.research_assistant_container import (
    ResearchAssistantContainer,
)
from src.research_assistant.interface.server.routers import research_assistant_router


def create_research_assistant_container(
    research_assistant_container: ResearchAssistantContainer,
) -> None:
    research_assistant_container.wire(
        packages=["src.research_assistant.interface.server.routers"]
    )


def setup_research_assistant_routes(app: FastAPI) -> None:
    """Register research assistant domain routes."""
    app.include_router(
        router=research_assistant_router.router,
        prefix="/v1",
        tags=["Research Assistant"],
    )


def bootstrap_research_assistant_domain(
    app: FastAPI,
    research_assistant_container: ResearchAssistantContainer,
) -> None:
    create_research_assistant_container(
        research_assistant_container=research_assistant_container
    )
    setup_research_assistant_routes(app=app)
