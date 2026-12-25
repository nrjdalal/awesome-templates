from __future__ import annotations

from typing import Any, Final, LiteralString
from uuid import uuid4

import structlog
from pydantic import BaseModel, Field

from src._core.application.usage_tracker import track_agent_usage
from src._core.domain.dtos.rag import QueryAnswerDTO
from src._core.domain.protocols.agent_usage_recorder_protocol import (
    AgentUsageRecorderProtocol,
)
from src._core.domain.protocols.prompt_provider_protocol import (
    PromptProviderProtocol,
)
from src._core.infrastructure.agent.registry import AgentSpec, register_agent
from src._core.infrastructure.llm.output_guard import check_agent_output
from src._core.infrastructure.llm.prompt_boundaries import (
    RESEARCH_SUMMARY_INSTRUCTIONS_TAIL,
    compose_instructions,
    escape_for_prompt_xml,
)
from src._core.infrastructure.prompt.registry import register_prompt
from src.research_assistant.infrastructure.agents.question_guard import guard_question

_logger = structlog.stdlib.get_logger(__name__)

AGENT_NAME: Final[str] = "research_summary"
_PROMPT_NAME: Final[str] = AGENT_NAME
_PERSONA: Final[LiteralString] = (
    "You condense retrieved material into short research notes. "
    "Keep only what helps answer the user's question, and keep source titles. "
    "If the material does not cover the question, say so plainly."
)
register_prompt(_PROMPT_NAME, _PERSONA)
register_agent(
    AgentSpec(
        name=AGENT_NAME,
        description="Condenses retrieved material into notes for the final answer.",
        prompt_names=(_PROMPT_NAME,),
    )
)


class _AgentSummary(BaseModel):
    summary: str = Field(..., description="The research notes")


class PydanticAISummaryAgent:
    """Summariser sub-agent of the research workflow."""

    def __init__(
        self,
        llm_model: Any,
        *,
        usage_recorder: AgentUsageRecorderProtocol,
        prompt_provider: PromptProviderProtocol,
        model_name: str,
        provider: str | None = None,
        guardrails_enabled: bool = True,
    ) -> None:
        from pydantic_ai import Agent

        self._usage_recorder = usage_recorder
        self._prompt_provider = prompt_provider
        self._model_name = model_name
        self._provider = provider
        self._guardrails_enabled = guardrails_enabled
        # Instructions are composed per run so the code-owned tail lands last;
        # see the matching note in ``pydantic_ai_answer_agent.py``.
        self._agent: Agent[None, _AgentSummary] = Agent(
            model=llm_model, output_type=_AgentSummary
        )

    async def summarise(self, question: str, retrieved: QueryAnswerDTO) -> str:
        snapshot = await self._prompt_provider.get_active(
            _PROMPT_NAME, default=_PERSONA
        )
        instructions = compose_instructions(
            snapshot.content, RESEARCH_SUMMARY_INSTRUCTIONS_TAIL
        )
        async with track_agent_usage(
            call_id=uuid4().hex,
            agent_name=AGENT_NAME,
            model=self._model_name,
            provider=self._provider,
            recorder=self._usage_recorder,
            prompt_snapshot=snapshot,
            strict_record=False,
        ) as capture:
            if self._guardrails_enabled:
                guard_question(_logger, agent=AGENT_NAME, question=question)
            result = await self._agent.run(
                format_summary_prompt(question, retrieved), instructions=instructions
            )
            # Before the output guard, so a blocked answer keeps its token cost.
            capture.set_result(result)
            summary = result.output.summary
            if self._guardrails_enabled:
                check_agent_output(
                    _logger,
                    agent=AGENT_NAME,
                    output=summary,
                    sources=[
                        retrieved.answer,
                        *(
                            text
                            for c in retrieved.citations
                            for text in (c.source_title, c.excerpt)
                        ),
                    ],
                    instructions=instructions,
                )
            return summary


def format_summary_prompt(question: str, retrieved: QueryAnswerDTO) -> str:
    """User-turn payload. Every dynamic field is escaped inside its own tag."""
    documents = "\n".join(
        "<document>"
        f"<title>{escape_for_prompt_xml(c.source_title)}</title>"
        f"<content>{escape_for_prompt_xml(c.excerpt)}</content>"
        "</document>"
        for c in retrieved.citations
    )
    return (
        f"<documents>\n{documents}\n</documents>\n"
        f"<draft_answer>{escape_for_prompt_xml(retrieved.answer)}</draft_answer>\n"
        f"<user_question>{escape_for_prompt_xml(question)}</user_question>"
    )
