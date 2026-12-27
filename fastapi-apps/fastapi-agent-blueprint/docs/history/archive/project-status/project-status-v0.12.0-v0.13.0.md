# Project Status — v0.12.0 → v0.13.0

Rows archived from `.claude/rules/project-status.md` when v0.13.0 shipped
(2026-12-27), following the release archive rule in
[`sync-guidelines.md`](../../../ai/shared/skills/sync-guidelines.md).
Narrative for these changes lives in `CHANGELOG.md` under `[0.13.0]`.

| Feature | Issue | Impact |
|---------|-------|--------|
| Prompt provider contract: inline personas, code-owned boundary tail composed last | #447 (ADR 066) | Real agent calls record prompt_name/source; DB-backed operator editing is a follow-up |
| Prompt store: /admin/prompts, `prompts` permission, append-only versions, audited | #451 (ADR 066) | Migration 0011; ledger records self + name@version; grant `prompts` to existing admins |
| Ledger parent linkage: nested agent calls record `parent_call_id` automatically | #454 (ADR 067) | Migration 0012; groundwork for the agent catalog and call tree (#455-#457) |
| Agent registry + `research_assistant` workflow (`POST /v1/research-assistant/ask`) | #455 (ADR 067) | Needs `pydantic-ai`, no LLM keys; a domain can declare a sibling `{domain}_container` |
| Agent catalog `/admin/agents`: diagram, recent runs, audited "Run sample" | #456 (ADR 067) | New fixed key `agents`; grant it to existing admins |
| Request call tree `/admin/ai_usage/request/{request_id}`, linked from AI Usage and `/admin/agents` | #457 (ADR 067) | Existing `ai_usage` permission; orphaned calls stay visible; latest 500 calls |
| MCP server: docs tools + `classify_text`, over HTTP and (dev only) stdio | #18 (ADR 068) | `mcp` extra, `MCP_ENABLED=true`; separate process on port 8002; guide in `docs/operations/mcp-server.md` |
| WebSocket guide + `examples/streaming_chat/` | #1 | No endpoint in the shipped server; runs after the copy to `src/`; deployments need the `websockets` package; guide in `docs/tutorial/websocket.md` |
| SSE endpoint + AsyncAPI page in `examples/streaming_chat/` | #233 | No address in the shipped server; `/asyncapi` only where `/docs` is; document generated from models and routes |
