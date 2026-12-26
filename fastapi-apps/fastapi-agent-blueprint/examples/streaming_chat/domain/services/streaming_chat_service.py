import asyncio
from collections.abc import AsyncGenerator


class StreamingChatService:
    """Answers a question in pieces.

    The answer is a fixed stand-in, so the example needs no LLM key. A real model
    would stream its tokens from the same method.
    """

    def __init__(self, piece_delay_seconds: float) -> None:
        self._piece_delay_seconds = piece_delay_seconds

    async def stream_answer(self, question: str) -> AsyncGenerator[str]:
        for word in f"You asked: {question}".split():
            await asyncio.sleep(self._piece_delay_seconds)
            yield f"{word} "
