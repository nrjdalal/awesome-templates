from __future__ import annotations

import structlog

from src._core.exceptions.llm_exceptions import PromptInjectionDetected
from src._core.infrastructure.llm.guardrail_telemetry import log_guardrail_event
from src._core.infrastructure.llm.guardrails import detect_prompt_injection


def guard_question(
    logger: structlog.stdlib.BoundLogger, *, agent: str, question: str
) -> None:
    """Block an obvious injection attempt before the agent calls the model."""
    rule = detect_prompt_injection(question)
    if rule is not None:
        # The rule name goes to the log only, never to the client.
        log_guardrail_event(
            logger, agent=agent, stage="input", rule=rule, action="block"
        )
        raise PromptInjectionDetected()
