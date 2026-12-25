from __future__ import annotations

from importlib.util import find_spec

from dependency_injector import containers, providers

from src._core.config import settings
from src._core.domain.services.rag_pipeline import RagPipeline
from src._core.infrastructure.rag.pydantic_ai_answer_agent import PydanticAIAnswerAgent
from src.ai_usage.domain.services.ai_usage_service import AiUsageService
from src.ai_usage.infrastructure.repositories.ai_usage_repository import (
    AiUsageRepository,
)
from src.classification.infrastructure.classifier.pydantic_ai_classifier import (
    PydanticAIClassifier,
)
from src.research_assistant.domain.services.research_assistant_service import (
    ResearchAssistantService,
)
from src.research_assistant.infrastructure.agents.pydantic_ai_summary_agent import (
    PydanticAISummaryAgent,
)
from src.research_assistant.infrastructure.workflow.pydantic_graph_research_workflow import (
    PydanticGraphResearchWorkflow,
)
from src.research_assistant.infrastructure.workflow.unavailable_research_workflow import (
    UnavailableResearchWorkflow,
)

# PydanticAI's own name for ``TestModel``, which ``core_container.llm_model``
# returns when no LLM is configured. Ledger rows need a model name.
_STUB_MODEL_NAME = "test"


def _workflow_selector() -> str:
    # Keyed on the package, not on ``settings.llm_model_name``: without an LLM the
    # same workflow runs on the core stub model, and so still writes the ledger
    # rows the call tree is built from (ADR 067).
    return "installed" if find_spec("pydantic_ai") else "unavailable"


class ResearchAssistantContainer(containers.DeclarativeContainer):
    core_container = providers.DependenciesContainer()
    # The live docs container, not a second copy: the in-memory vector store is
    # state inside it (see ``register_domain_containers``).
    docs_container = providers.DependenciesContainer()

    ai_usage_repository = providers.Singleton(
        AiUsageRepository,
        database=core_container.database,
    )
    ai_usage_recorder = providers.Singleton(
        AiUsageService,
        ai_usage_repository=ai_usage_repository,
    )

    # The classification and docs containers swap in plain stubs that record no
    # usage when no LLM is configured. The two existing agents are therefore built
    # here on ``llm_model``, which is a stub model in that case.
    classifier = providers.Singleton(
        PydanticAIClassifier,
        llm_model=core_container.llm_model,
        guardrails_enabled=settings.guardrails_enabled,
        usage_recorder=ai_usage_recorder,
        model_name=settings.llm_model_name or _STUB_MODEL_NAME,
        provider=settings.llm_provider,
        prompt_provider=core_container.prompt_provider,
    )
    retrieval_agent = providers.Singleton(
        PydanticAIAnswerAgent,
        llm_model=core_container.llm_model,
        guardrails_enabled=settings.guardrails_enabled,
        usage_recorder=ai_usage_recorder,
        model_name=settings.llm_model_name or _STUB_MODEL_NAME,
        provider=settings.llm_provider,
        prompt_provider=core_container.prompt_provider,
    )
    rag_pipeline = providers.Singleton(
        RagPipeline,
        embedder=docs_container.embedder,
        vector_store=docs_container.chunk_vector_store,
        answer_agent=retrieval_agent,
    )
    summary_agent = providers.Singleton(
        PydanticAISummaryAgent,
        llm_model=core_container.llm_model,
        guardrails_enabled=settings.guardrails_enabled,
        usage_recorder=ai_usage_recorder,
        model_name=settings.llm_model_name or _STUB_MODEL_NAME,
        provider=settings.llm_provider,
        prompt_provider=core_container.prompt_provider,
    )

    workflow = providers.Selector(
        _workflow_selector,
        installed=providers.Singleton(
            PydanticGraphResearchWorkflow,
            llm_model=core_container.llm_model,
            classifier=classifier,
            rag_pipeline=rag_pipeline,
            summary_agent=summary_agent,
            guardrails_enabled=settings.guardrails_enabled,
            usage_recorder=ai_usage_recorder,
            model_name=settings.llm_model_name or _STUB_MODEL_NAME,
            provider=settings.llm_provider,
            prompt_provider=core_container.prompt_provider,
        ),
        unavailable=providers.Singleton(UnavailableResearchWorkflow),
    )

    research_assistant_service = providers.Factory(
        ResearchAssistantService,
        workflow=workflow,
    )
