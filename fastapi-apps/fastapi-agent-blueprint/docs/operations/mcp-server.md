# MCP Server — Tools for AI Clients

This document covers the MCP server
([#18](https://github.com/Mr-DooSun/fastapi-agent-blueprint/issues/18)): how to start
it, connect a client, and run it in production. The design and its limits are recorded
in [ADR 068](../history/068-mcp-server-interface.md).

The server is a separate, optional process. It is off by default, and the API server and
worker do not need it.

## Tools

| Tool | What it does | Limits |
|---|---|---|
| `docs_list_documents` | Lists stored documents, newest first, without their content | 20 per page |
| `docs_get_document` | Reads one document, in parts when it is long | 20,000 characters per call |
| `classify_text` | Classifies a text, optionally into given categories | 50,000 characters, 50 categories |

No tool creates, changes or deletes data. Access is the same as on the REST API: every
customer may read every document.

`classify_text` calls the LLM that the backend is configured with, and each call is
recorded in the AI usage ledger. With no `LLM_PROVIDER` it returns a fixed stub answer.

## Choose a transport

| | HTTP | stdio |
|---|---|---|
| Who starts the server | You | The AI client, on your machine |
| Who the caller is | The owner of the access token sent with each request | One user you configure |
| stg / prod | Yes | No, it does not start |

Use stdio to try the tools on your own machine. Use HTTP for everything else.

## Settings

Install the extra and set two variables in `_env/local.env`:

```bash
uv sync --extra mcp
```

```bash
MCP_ENABLED=true
JWT_SECRET_KEY=<the value the API server uses>
```

## HTTP

```bash
make mcp    # http://127.0.0.1:8002/mcp
```

Every request needs a customer access token, the one `POST /v1/auth/login` returns as
`accessToken`. This program logs in, lists the tools and reads the first documents:

```python
import asyncio

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    async with httpx2.AsyncClient() as http:
        login = await http.post(
            "http://127.0.0.1:8001/v1/auth/login",
            json={"username": "<username>", "password": "<password>"},
        )
        token = login.raise_for_status().json()["data"]["accessToken"]
        http.headers["Authorization"] = f"Bearer {token}"
        transport = streamable_http_client("http://127.0.0.1:8002/mcp", http_client=http)
        async with Client(transport) as client:
            for tool in (await client.list_tools()).tools:
                print(tool.name)
            result = await client.call_tool("docs_list_documents", {"page_size": 5})
            print(result.structured_content)


asyncio.run(main())
```

Access tokens expire after 15 minutes by default (`JWT_ACCESS_TOKEN_MINUTES`).
A program can get a new one from `POST /v1/auth/refresh`. A desktop client that stores
one fixed token stops working when it expires, and the server does not offer the OAuth
login some clients expect.

## stdio

Add the ID of an existing user to `_env/local.env`:

```bash
MCP_STDIO_USER_ID=1
```

Then register the command with the client. For Claude Code:

```bash
claude mcp add blueprint -- \
  uv run --directory /path/to/this/repository python run_mcp_local.py --env local --stdio
```

Clients configured by a JSON file usually take the same command like this:

```json
{
  "mcpServers": {
    "blueprint": {
      "command": "uv",
      "args": [
        "run", "--directory", "/path/to/this/repository",
        "python", "run_mcp_local.py", "--env", "local", "--stdio"
      ]
    }
  }
}
```

The user ID is not a login. Whoever can start the process already has the database
credentials in `_env/local.env`; the ID only says who the calls are made as.

## Production

- Set `MCP_ALLOWED_HOSTS` to the public host names, for example `["mcp.example.com"]`.
  In stg/prod the settings check fails without it, and `*` is refused everywhere.
- Put a reverse proxy with TLS in front. The process speaks plain HTTP and listens on
  `MCP_HOST` / `MCP_PORT`, by default `127.0.0.1:8002`.
- Start it with `python -m src._apps.mcp`, which reads the process environment.
- Set `MCP_ALLOWED_ORIGINS` only if browser pages call the server. Other clients send no
  `Origin`.
- There is no rate limit. Set one in the proxy, above all for `classify_text`, where each
  call can cost money.
- Failures are logged, not sent to Slack or Discord.

## Logs

Each call writes one `mcp_tool_call` record with the tool, user ID, request ID, duration
and outcome. It never contains arguments or results.

| `outcome` | Meaning |
|---|---|
| `ok` | The tool answered |
| `refused` | Wrong arguments, an unknown tool, or a result over 256 KB |
| `failed` | An expected error; the client got its message |
| `error` | An unexpected error; the client got no details |
| `cancelled` | The client went away before the answer |

`error`, and `failed` with a server-side cause, also write `mcp_tool_failed` with the
types and code locations of the error, without its text. Over stdio all logs go to stderr.

The request ID leads to the ledger: `/admin/ai_usage/request/{request_id}` shows the LLM
calls behind a `classify_text` call. If the client went away, the row has the status
`error` and the code `CANCELLED`.

## When it does not work

| Symptom | Cause |
|---|---|
| `The MCP server is disabled` | `MCP_ENABLED` is not `true` |
| `The MCP server needs the mcp extra` | Run `uv sync --extra mcp` |
| `requires JWT_SECRET_KEY to be set` | Set it to the API server's value |
| Every request gets `401` | The token expired, or the two processes have different `JWT_SECRET_KEY` values |
| `421` | The `Host` header is not in `MCP_ALLOWED_HOSTS` |
| `403` | The `Origin` header is not in `MCP_ALLOWED_ORIGINS` |
| `does not start in 'prod'` | stdio is for development; use HTTP |
| `no such user` | `MCP_STDIO_USER_ID` names no user in this database |

## Add a tool

A domain exposes a tool only by declaring it under `src/{domain}/interface/mcp/`.
Nothing is derived from its services. `src/classification/interface/mcp/` is the smallest
example:

1. Declare the result as a `McpToolResult`. Only its fields are sent.
2. Declare the function with `@registry.tool(...)`. Put a bound on every parameter.
3. Register it in `bootstrap/{domain}_bootstrap.py`; the process finds the module itself.
4. Update `tests/unit/_apps/mcp_server/exposed_tools.json`. The failing test prints the
   new content. Review it: it is what every connected client will see.

Every tool is published as read-only. A tool that writes needs a decision of its own; see
ADR 068.
