# 068. MCP Server Interface — A Separate Process with Explicitly Declared Tools

- Status: Accepted
- Date: 2026-12-26
- Record type: contemporaneous
- Decision evidence: the [approved packet on #18](https://github.com/Mr-DooSun/fastapi-agent-blueprint/issues/18#issuecomment-8087124603). The owner approved all six decisions on 2026-12-26.
- Related issue: #18
- Amends / supersedes: none
- Related: [ADR 042](042-optional-infrastructure-di-pattern.md) (optional extras), [ADR 049](049-admin-identity-realm-separation.md) (separate admin token realm), [ADR 017](017-exception-handling-strategy.md) (curated error messages)

## Summary

AI clients can call selected domain services as MCP tools. The MCP server is a separate,
optional process that is off by default, built on the official MCP Python SDK. A domain
exposes a tool only by declaring it. Callers authenticate with the customer access token
of the REST API and get the same access as there.

## Background

- **Trigger.** #18 asked for a "FastMCP" interface next to server and worker, with
  tools built from domain services, reuse of the DI container and domain discovery,
  and the SSE and stdio transports.
- **What changed since the issue was written.** The MCP specification replaced the
  HTTP+SSE transport with Streamable HTTP and classifies the old one as deprecated.
  The official SDK renamed its `FastMCP` class to `MCPServer` in 2.x, while `fastmcp`
  continued as a separate package.
- **Decision type:** upfront design, checked with a throwaway prototype.

## Problem

1. An MCP tool is a new way into the domain services. What is exposed, to whom, and
   which fields leave must not depend on what a service happens to offer.
2. The dependency must stay optional and must not move the versions of the existing
   server.
3. The process is reachable over a network, by clients that act on text they read.

## Alternatives Considered

### Library
- **Official SDK `mcp` 2.x (selected).** Resolving it leaves the packages of a core
  install unchanged on Python 3.12–3.14. The lock file for Python 3.15 changes in four
  packages; see Consequences.
- **`fastmcp` 4.x.** It has more features, but needs Starlette 1.x. Resolving it moved
  FastAPI 0.128.0 to 0.168.5 and Starlette 0.50.0 to 1.11.2 for every install, and 4
  existing tests failed. The latest 3.x has the same requirement.

### Process
- **Separate process (selected).** The API server gets no new address, and the MCP
  server can be stopped and scaled on its own. stdio needs its own process anyway.
- **Mounted on the API server.** No extra process, but a new public path on a server
  that did not ask for one, and shared failures and load.

### Exposure
- **Explicit declaration per tool (selected).**
- **Deriving tools from service methods or from OpenAPI.** Less code, but a new method
  or route would be exposed without anyone deciding it.

### Authentication over HTTP
- **The customer access token (selected).** No new endpoint, table or secret.
- **Long-lived personal tokens, or OAuth with an authorization server.** Better for
  desktop clients, but each is a feature of its own with new API and storage.

## Decision

1. Use `mcp>=2.4,<3` as the optional extra `mcp`.
2. Support Streamable HTTP and stdio. Do not implement the SSE transport.
3. Run it as its own process from `src/_apps/mcp/`. It is off unless `MCP_ENABLED=true`.
4. A domain declares its tools under `src/{domain}/interface/mcp/`. A domain without
   that package exposes nothing. The first tools are `docs_list_documents`,
   `docs_get_document` and `classify_text`; none creates, updates or deletes.
5. HTTP requests need a customer access token. The user is looked up on every request.
   Refresh tokens and admin-realm tokens are refused.
6. stdio acts as one configured user (`MCP_STDIO_USER_ID`) and does not start in stg/prod.
   The ID says who is calling. It protects nothing, because whoever starts the process
   already holds the database credentials.

## Rationale

- **One path for every call.** `McpToolServer.call_tool` refuses undeclared arguments,
  bounds the result, chooses which error text may leave and writes the log record. A
  domain cannot forget these, because it only declares functions.
- **Bounds live on the parameters.** The same annotation validates a call and is
  published to the client.
- **Five size limits.** A request body holds at most 1 MB, a text to classify 50,000
  characters, a document list 20 entries, one part of a document 20,000 characters, and a
  result 256 KB. A part is cut shorter when its characters grow in JSON, so that every
  document can be read to its end.
- **Log records name the place, not the data.** A failed call is logged with the types and
  code locations of its errors. Their text is left out, because a database error quotes
  its SQL and the bound values.
- **A lost client cancels its call.** The SDK does this for protocol 2026-07-28. A small
  middleware does it for older protocols. The tool is cancelled once and may finish its
  cleanup, so that a database connection goes back to the pool. The wait for that cleanup
  has no time limit: a tool that ignores its cancellation, or cleans up slowly, holds the
  request and the shutdown of the process for as long as it runs.
- **Unset means closed.** Off by default, bound to loopback, loopback `Host` only, no
  browser `Origin`. In stg/prod the accepted hosts must be named, and a wildcard is
  rejected everywhere.

### Self-check
- [x] Does this decision address the root cause, not just the symptom? — Services had no
  tool interface; this adds one with its own contract instead of wrapping REST.
- [x] Is this the right approach for the current project scale? — One optional process
  and one optional dependency; nothing else changes for those who do not use it.
- [x] Will a reader understand "why" 6 months from now without extra context? — The
  library, transport and process choices are recorded with what ruled out the others.
- [x] Am I recording the decision process, or justifying a conclusion? — The issue asked
  for FastMCP and SSE; both were checked and changed for the reasons above.

## Consequences

- **Not an OAuth resource server.** REST and MCP count as one service with one token
  audience. The MCP specification wants tokens issued for the MCP server itself, and
  OAuth metadata to discover how to get one. This server offers neither, so a client
  that insists on the OAuth flow cannot connect.
- **Access tokens live 15 minutes by default.** That suits programs that refresh them.
  It is inconvenient for a desktop client that stores one token.
- **`JWT_SECRET_KEY` must be set** to the value of the API server when MCP is enabled.
  With the auto-generated secret of a zero-config start, each process has its own and
  every token would be refused; settings validation reports this at start.
- **Process memory is not shared.** With `VECTOR_STORE_TYPE=inmemory` the vectors live in
  the API server, so a docs question from this process would always find nothing. That
  is why no such tool exists.
- **Documents have no owner.** Any authenticated customer can read every document over
  REST, and therefore over MCP. A per-user rule must be added in the service, where it
  covers both.
- **Document content is untrusted input for the client's model.** The tool description
  says so; the server cannot enforce how a client treats it.
- **Failures are logged, not alerted.** The webhook alerts of #17 / #310 cover the HTTP
  API and the worker. An MCP failure writes `mcp_tool_failed`.
- **TLS belongs in front.** The process speaks plain HTTP and binds to loopback. To accept
  clients from other machines, put a reverse proxy with TLS in front of it and name the
  public host in `MCP_ALLOWED_HOSTS`. Access tokens would otherwise cross the network in
  the clear.
- **Python 3.15 is locked differently.** The SDK requires a newer pydantic there, so the
  lock file holds a second version of pydantic, pydantic-core, typing-extensions and
  typing-inspection for Python 3.15 or later. No working install changes: the lock file
  before this decision cannot be installed on 3.15 either, because `psycopg-binary` 3.3.2
  has no build for it.
- **No rate limit**, as on the REST API. `classify_text` can cost money on every call.
- **Revisit when** desktop clients become a main use (long-lived tokens or OAuth), a
  write tool is requested, or S3 Vectors deployments want a docs question tool.
