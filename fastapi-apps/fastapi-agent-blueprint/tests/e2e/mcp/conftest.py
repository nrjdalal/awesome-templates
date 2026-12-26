from __future__ import annotations

import asyncio
import importlib.util
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
import uvicorn
from starlette.types import ASGIApp

from src._apps.mcp.di.container import create_mcp_container


@asynccontextmanager
async def serve(app: ASGIApp) -> AsyncIterator[str]:
    """Serve ``app`` on a real socket; yield its MCP address.

    The socket is bound here and handed over, so no other process can be behind
    the port the client is told to use.
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    task.result()
                await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
    finally:
        server.should_exit = True
        await task
        listener.close()


@pytest.fixture(autouse=True)
def no_model_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever LLM the shell or a ``.env`` configures, no test here calls it."""
    if importlib.util.find_spec("pydantic_ai"):
        from pydantic_ai import models

        monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", False)


@pytest_asyncio.fixture(scope="session")
async def mcp_container(test_db):
    container = create_mcp_container()
    container.core_container().database.override(test_db)
    yield container
    container.core_container().database.reset_override()


# Not session scope: a server left running can hang later tests. Some replace
# ``asyncio.sleep`` with a function that returns at once, and uvicorn's main loop
# then never gives control back.
@pytest_asyncio.fixture(scope="module")
async def mcp_url(mcp_container) -> AsyncIterator[str]:
    # Not at the top: a conftest that fails to import stops the whole test run
    # of an install without the `mcp` extra.
    from src._apps.mcp.bootstrap import build_http_app

    async with serve(build_http_app(mcp_container)) as url:
        yield url
