from __future__ import annotations

from typing import Any, Final, LiteralString
from uuid import uuid4

import structlog
from pydantic import BaseModel, Field

from src._core.application.usage_tracker import AgentUsageCapture, track_agent_usage
from src._core.domain.protocols.agent_usage_recorder_protocol import (
    AgentUsageRecorderProtocol,
)
from src._core.domain.protocols.prompt_provider_protocol import (
    PromptProviderProtocol,
)
from src._core.domain.services.rag_pipeline import RagPipeline
from src._core.infrastructure.agent.registry import AgentSpec, register_agent
from src._core.infrastructure.llm.output_guard import check_agent_output
from src._core.infrastructure.llm.prompt_boundaries import (
    RESEARCH_ANSWER_INSTRUCTIONS_TAIL,
    compose_instructions,
    escape_for_prompt_xml,
)
from src._core.infrastructure.prompt.registry import register_prompt
from src.classification.domain.protocols.classifier_protocol import ClassifierProtocol
from src.research_assistant.domain.dtos.research_dto import ResearchAnswerDTO
from src.research_assistant.domain.protocols.summary_agent_protocol import (
    SummaryAgentProtocol,
)
from src.research_assistant.infrastructure.agents.question_guard import guard_question
from src.research_assistant.infrastructure.workflow.research_state import (
    ResearchDeps,
    ResearchState,
)

_logger = structlog.stdlib.get_logger(__name__)

AGENT_NAME: Final[str] = "research_assistant"
_PROMPT_NAME: Final[str] = AGENT_NAME
_PERSONA: Final[LiteralString] = (
    "You are a research assistant. "
    "Write the final answer to the user's question from the research notes. "
    "Match the form to the question type: steps for how_to, a side-by-side "
    "for comparison, a direct answer for factual. "
    "Cite sources as [source_title]. "
    "If the notes do not contain the answer, say so plainly."
)


def _load_graph() -> Any:
    from src.research_assistant.infrastructure.workflow.research_graph import (
        research_graph,
    )

    return research_graph


register_prompt(_PROMPT_NAME, _PERSONA)
register_agent(
    AgentSpec(
        name=AGENT_NAME,
        description=(
            "Classifies a question, retrieves documents, summarises them and "
            "writes the final answer."
        ),
        prompt_names=(_PROMPT_NAME,),
        sub_agents=("classification", "docs_answer", "research_summary"),
        graph=_load_graph,
    )
)


class _AgentAnswer(BaseModel):
    answer: str = Field(..., description="The final answer text")


class PydanticGraphResearchWorkflow:
    """The workflow agent: runs the graph and makes the final answer call itself.

    The whole run is one tracked call. Sub-agents run inside it, so the ledger
    links each of them to this row without passing anything around (#454).

    Usage objects are deliberately not shared between the agents
    (``agent.run(usage=...)``). A shared object accumulates, so every later row
    would repeat the tokens of the earlier ones and ledger totals would count
    them more than once. This row holds only the tokens of the final answer.
    """

    def __init__(
        self,
        llm_model: Any,
        *,
        classifier: ClassifierProtocol,
        rag_pipeline: RagPipeline[Any],
        summary_agent: SummaryAgentProtocol,
        usage_recorder: AgentUsageRecorderProtocol,
        prompt_provider: PromptProviderProtocol,
        model_name: str,
        provider: str | None = None,
        guardrails_enabled: bool = True,
    ) -> None:
        from pydantic_ai import Agent

        self._graph = _load_graph()
        self._classifier = classifier
        self._rag_pipeline = rag_pipeline
        self._summary_agent = summary_agent
        self._usage_recorder = usage_recorder
        self._prompt_provider = prompt_provider
        self._model_name = model_name
        self._provider = provider
        self._guardrails_enabled = guardrails_enabled
        self._agent: Agent[None, _AgentAnswer] = Agent(
            model=llm_model, output_type=_AgentAnswer
        )

    async def run(self, question: str) -> ResearchAnswerDTO:
        snapshot = await self._prompt_provider.get_active(
            _PROMPT_NAME, default=_PERSONA
        )
        instructions = compose_instructions(
            snapshot.content, RESEARCH_ANSWER_INSTRUCTIONS_TAIL
        )
        state = ResearchState(question=question)

        async with track_agent_usage(
            call_id=uuid4().hex,
            agent_name=AGENT_NAME,
            model=self._model_name,
            provider=self._provider,
            recorder=self._usage_recorder,
            prompt_snapshot=snapshot,
            strict_record=False,
        ) as capture:
            # Checked before any sub-agent runs, so a blocked question costs nothing.
            if self._guardrails_enabled:
                guard_question(_logger, agent=AGENT_NAME, question=question)

            async def write_answer(state: ResearchState) -> str:
                return await self._write_answer(state, instructions, capture)

            answer = await self._graph.run(
                state=state,
                deps=ResearchDeps(
                    classifier=self._classifier,
                    rag_pipeline=self._rag_pipeline,
                    summary_agent=self._summary_agent,
                    write_answer=write_answer,
                ),
            )

        return ResearchAnswerDTO(
            answer=answer,
            question_type=state.question_type,
            summary=state.summary,
            citations=state.retrieved.citations,
            retrieved_count=state.retrieved_count,
        )

    async def _write_answer(
        self, state: ResearchState, instructions: str, capture: AgentUsageCapture
    ) -> str:
        result = await self._agent.run(
            format_answer_prompt(state), instructions=instructions
        )
        # Before the output guard, so a blocked answer keeps its token cost.
        capture.set_result(result)
        answer = result.output.answer
        if self._guardrails_enabled:
            check_agent_output(
                _logger,
                agent=AGENT_NAME,
                output=answer,
                sources=[
                    state.summary,
                    *(c.source_title for c in state.retrieved.citations),
                ],
                instructions=instructions,
            )
        return answer


def format_answer_prompt(state: ResearchState) -> str:
    """User-turn payload. Every dynamic field is escaped inside its own tag."""
    # dict.fromkeys: chunks of one document share a title.
    titles = dict.fromkeys(c.source_title for c in state.retrieved.citations)
    sources = "\n".join(
        f"<source>{escape_for_prompt_xml(title)}</source>" for title in titles
    )
    return (
        f"<question_type>{state.question_type}</question_type>\n"
        f"<sources>\n{sources}\n</sources>\n"
        f"<research_notes>{escape_for_prompt_xml(state.summary)}</research_notes>\n"
        f"<user_question>{escape_for_prompt_xml(state.question)}</user_question>"
    )
