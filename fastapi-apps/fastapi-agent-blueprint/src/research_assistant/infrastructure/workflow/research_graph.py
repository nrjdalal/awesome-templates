"""The research workflow as an executable graph (#455, ADR 067).

This is the only definition of the flow: the workflow runs this graph, and
``research_graph.render()`` returns the Mermaid source of the same object.

Import it lazily. ``pydantic-graph`` comes with the ``pydantic-ai`` extra.
"""

from __future__ import annotations

from typing import cast

from pydantic_graph import GraphBuilder, StepContext

from src.research_assistant.domain.dtos.research_dto import QuestionType
from src.research_assistant.infrastructure.workflow.research_state import (
    QUESTION_TYPES,
    ResearchDeps,
    ResearchState,
)

_builder = GraphBuilder(
    name="research_assistant",
    state_type=ResearchState,
    deps_type=ResearchDeps,
    output_type=str,
)


@_builder.step
async def classify(ctx: StepContext[ResearchState, ResearchDeps, None]) -> None:
    result = await ctx.deps.classifier.classify(
        text=ctx.state.question, categories=list(QUESTION_TYPES)
    )
    # The category is free text from a model, so only a known one is used.
    if result.category in QUESTION_TYPES:
        ctx.state.question_type = cast(QuestionType, result.category)


@_builder.step
async def retrieve(ctx: StepContext[ResearchState, ResearchDeps, None]) -> None:
    ctx.state.retrieved, chunks = await ctx.deps.rag_pipeline.answer(ctx.state.question)
    ctx.state.retrieved_count = len(chunks)


@_builder.step
async def summarise(ctx: StepContext[ResearchState, ResearchDeps, None]) -> None:
    ctx.state.summary = await ctx.deps.summary_agent.summarise(
        ctx.state.question, ctx.state.retrieved
    )


@_builder.step
async def answer(ctx: StepContext[ResearchState, ResearchDeps, None]) -> str:
    return await ctx.deps.write_answer(ctx.state)


_builder.add(
    _builder.edge_from(_builder.start_node).to(classify),
    _builder.edge_from(classify).to(retrieve),
    _builder.edge_from(retrieve).to(summarise),
    _builder.edge_from(summarise).to(answer),
    _builder.edge_from(answer).to(_builder.end_node),
)

research_graph = _builder.build()
