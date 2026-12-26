"""The MCP server as a client starts it: a process of its own over stdio (#18)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

import pytest
import pytest_asyncio

pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from src._apps.mcp.stdio import require_user
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Base, Database
from src.docs.infrastructure.database.models.document_model import DocumentModel
from src.user.infrastructure.database.models.user_model import UserModel

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ARGUMENTS = ["-m", "src._apps.mcp", "--stdio"]


@pytest_asyncio.fixture
async def environment(tmp_path: Path) -> AsyncIterator[dict[str, str]]:
    """Settings of a server process with a database file of its own.

    Start it in ``tmp_path``: in the repository root it would read a developer's
    ``.env``, and with that call a real LLM.
    """
    path = tmp_path / "mcp.db"
    database = Database(
        database_engine="sqlite",
        database_user="",
        database_password="",
        database_host="",
        database_port=0,
        database_name=str(path),
        config=DatabaseConfig(echo=False),
    )
    async with database.async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with database.session() as session:
        user = UserModel(
            id=4711,  # not the ID a first user gets
            username="caller",
            full_name="Caller",
            email="c@example.com",
            password="-",
        )
        session.add_all([user, DocumentModel(title="Refund policy", content="30 days")])
        await session.commit()
        user_id = user.id
    await database.dispose()
    yield {
        "PYTHONPATH": str(_REPO_ROOT),
        "ENV": "quickstart",
        "DATABASE_ENGINE": "sqlite",
        "DATABASE_NAME": str(path),
        "DATABASE_USER": "unused",
        "DATABASE_PASSWORD": "unused",
        "DATABASE_HOST": "unused",
        "DATABASE_PORT": "0",
        # As noisy as it gets: none of it may reach stdout.
        "DATABASE_ECHO": "true",
        "LOG_LEVEL": "DEBUG",
        "BROKER_TYPE": "inmemory",
        "JWT_SECRET_KEY": "stdio-test-secret-" + "x" * 32,
        "MCP_ENABLED": "true",
        "MCP_STDIO_USER_ID": str(user_id),
    }


@pytest.mark.parametrize(
    ("mode", "protocol"), [("auto", "2026-07-28"), ("legacy", "2025-11-25")]
)
async def test_a_client_lists_and_calls_the_tools(
    environment, tmp_path: Path, mode: Literal["auto", "legacy"], protocol: str
):
    server = StdioServerParameters(
        command=sys.executable, args=_ARGUMENTS, env=environment, cwd=tmp_path
    )
    with (tmp_path / "stderr.log").open("w+") as errors:
        async with asyncio.timeout(60):
            async with Client(stdio_client(server, errors), mode=mode) as client:
                assert client.session.protocol_version == protocol
                tools = {tool.name for tool in (await client.list_tools()).tools}
                listed = await client.call_tool("docs_list_documents", {})
                classified = await client.call_tool(
                    "classify_text", {"text": "Money back", "categories": ["refund"]}
                )
        errors.seek(0)
        written = errors.read()

    assert tools == {"docs_list_documents", "docs_get_document", "classify_text"}
    assert listed.structured_content is not None
    (document,) = listed.structured_content["documents"]
    assert document["title"] == "Refund policy"
    assert classified.structured_content is not None
    assert classified.structured_content["category"] == "refund"
    calls = [line.split() for line in written.splitlines() if "mcp_tool_call" in line]
    assert len(calls) == 2
    # Whole fields: ``user_id=47`` must not pass for ``user_id=4711``.
    caller = f"user_id={environment['MCP_STDIO_USER_ID']}"
    assert all(caller in fields for fields in calls)


async def test_stdout_carries_the_protocol_only_and_the_process_ends(
    environment, tmp_path: Path
):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *_ARGUMENTS,
        # Not the whole environment: it can name an LLM as well.
        env={"PATH": os.environ["PATH"]} | environment,
        cwd=tmp_path,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None
    assert process.stderr is not None
    errors = asyncio.create_task(process.stderr.read())
    answers: list[Any] = []
    try:
        async with asyncio.timeout(60):
            for message in _LEGACY_SESSION:
                process.stdin.write(json.dumps(message).encode() + b"\n")
                if "id" in message:
                    answers.append(json.loads(await process.stdout.readline()))
            # The client is gone: the server has nothing left to do.
            process.stdin.close()
            rest = await process.stdout.read()
            status = await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
    written = (await errors).decode()

    assert [answer["id"] for answer in answers] == [1, 2]
    assert answers[1]["result"]["structuredContent"]["total_documents"] == 1
    assert (rest, status) == (b"", 0)
    # The noise exists, and it is on the other stream.
    assert "FROM document" in written
    assert "mcp_tool_call" in written


_LEGACY_SESSION: list[dict[str, Any]] = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "docs_list_documents", "arguments": {}},
    },
]


async def test_an_unknown_user_is_reported_at_the_start(mcp_container):
    with pytest.raises(SystemExit, match="no such user"):
        await require_user(mcp_container, 2**31 - 1)
