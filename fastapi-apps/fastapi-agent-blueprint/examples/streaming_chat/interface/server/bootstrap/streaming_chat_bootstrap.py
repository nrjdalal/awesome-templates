from fastapi import FastAPI

from src._core.config import settings

from ....infrastructure.di.streaming_chat_container import StreamingChatContainer
from ..routers import asyncapi_router, streaming_chat_router


def bootstrap_streaming_chat_domain(
    app: FastAPI, streaming_chat_container: StreamingChatContainer
) -> None:
    streaming_chat_container.wire(modules=[streaming_chat_router])
    app.include_router(streaming_chat_router.router, prefix="/v1")
    if settings.is_dev:  # like /docs
        app.include_router(asyncapi_router.router)
