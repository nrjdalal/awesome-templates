"""Output guardrail shared by every agent that answers from sources (#197 Phase 3).

Moved out of the RAG answer agent when a second and third agent needed the same
check (#455), so the blocking policy exists once.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

import structlog

from src._core.exceptions.llm_exceptions import GuardrailBlocked
from src._core.infrastructure.llm.guardrail_telemetry import log_guardrail_event
from src._core.infrastructure.llm.guardrails import find_prompt_leak, scan_pii

# PII token types precise enough to BLOCK on fabrication. ``email`` (``@`` anchor)
# and ``ipv4`` (range-validated dotted quad) rarely collide with non-PII text;
# ``phone`` is a bare digit run that collides with dates / invoice numbers / IDs,
# so phone fabrication is logged but NOT blocked (codex completion-gate MEDIUM).
_BLOCKING_PII_TYPES: Final[frozenset[str]] = frozenset({"email", "ipv4"})


def check_agent_output(
    logger: structlog.stdlib.BoundLogger,
    *,
    agent: str,
    output: str,
    sources: Iterable[str],
    instructions: str,
) -> None:
    """Block fabricated *precise* PII; log everything else.

    PII fabrication = PII in ``output`` that is absent from every text in
    ``sources``. Pass every source text that reached the prompt.

    Severity follows the precise-block / fuzzy-log doctrine BY PII TYPE:
    ``email`` and ``ipv4`` have structural anchors (``@``, range-validated
    dotted quad) → precise → BLOCK. ``phone`` is a bare digit run that
    collides with dates, invoice numbers, and IDs → fuzzy → LOG-ONLY,
    never block (a 422 on a legitimately-cited date would be a worse
    outcome than missing an invented phone number). Verbatim prompt leak
    is also log-only.

    Only the count + token TYPES are logged — never the PII values.
    """
    source_pii: set[str] = set()
    for source in sources:
        source_pii |= scan_pii(source)

    fabricated = scan_pii(output) - source_pii
    if fabricated:
        blocking = {
            token
            for token in fabricated
            if token.split(":", 1)[0] in _BLOCKING_PII_TYPES
        }
        fuzzy = fabricated - blocking
        if fuzzy:
            log_guardrail_event(
                logger,
                agent=agent,
                stage="output",
                rule="pii_fabrication_fuzzy",
                action="log",
                count=len(fuzzy),
                types=sorted({t.split(":", 1)[0] for t in fuzzy}),
            )
        if blocking:
            log_guardrail_event(
                logger,
                agent=agent,
                stage="output",
                rule="pii_fabrication",
                action="block",
                count=len(blocking),
                types=sorted({t.split(":", 1)[0] for t in blocking}),
            )
            raise GuardrailBlocked()

    if find_prompt_leak(output, instructions):
        log_guardrail_event(
            logger,
            agent=agent,
            stage="output",
            rule="prompt_leak",
            action="log",
        )
