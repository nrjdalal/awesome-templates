from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerLimits:
    """What one answer may use when it is the whole response (SSE)."""

    answer_seconds: float = 120
