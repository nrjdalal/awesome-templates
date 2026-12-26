"""/admin/agents (#456): what it shows, to whom, and how a sample run behaves."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

pytest.importorskip("nicegui")

import structlog  # noqa: E402
from asgi_correlation_id import correlation_id  # noqa: E402
from nicegui import ui  # noqa: E402

from src._apps.admin.pages import agents  # noqa: E402
from src._core.config import settings  # noqa: E402
from src._core.exceptions.base_exception import BaseCustomException  # noqa: E402
from src._core.infrastructure.admin.audit import AdminAction, AuditResult  # noqa: E402
from src._core.infrastructure.admin.error_handler import (  # noqa: E402
    AdminErrorHandler,
)
from src._core.infrastructure.admin.layout import admin_layout  # noqa: E402
from src._core.infrastructure.admin.theme import AdminClasses  # noqa: E402
from src._core.infrastructure.agent import registry  # noqa: E402
from src._core.infrastructure.agent.registry import AgentSpec  # noqa: E402
from src.admin_identity.domain.dtos.admin_identity_dto import (  # noqa: E402
    AdminSessionDTO,
)
from src.ai_usage.domain.dtos.ai_usage_dto import AiUsageDTO  # noqa: E402
from tests.factories.ai_usage_factory import make_ai_usage_dto  # noqa: E402


class _Graph:
    def render(self) -> str:
        return "stateDiagram-v2\n  first --> second"


class _Runs:
    def __init__(self, calls: list[AiUsageDTO] | Exception) -> None:
        self.calls = calls
        self.limits: list[int] = []

    async def get_recent_top_level_calls(self, *, limit: int) -> list[AiUsageDTO]:
        self.limits.append(limit)
        if isinstance(self.calls, Exception):
            raise self.calls
        return self.calls


class _Audit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def log(self, **kwargs: Any) -> None:
        self.entries.append({**kwargs, "correlation_id": correlation_id.get()})


@pytest.fixture
def client():
    from nicegui.client import Client
    from nicegui.page import page as Page

    # Not entered here: NiceGUI's slot stack belongs to one asyncio task, and an
    # async test runs in another one than this fixture.
    return Client(Page("/_agents_page_test"))


@pytest.fixture(autouse=True)
def page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        registry,
        "_REGISTRY",
        {
            spec.name: spec
            for spec in (
                AgentSpec(name="helper", description="Helps.", prompt_names=("hp",)),
                AgentSpec(
                    name="flow",
                    description="Runs the flow.",
                    prompt_names=("fp",),
                    sub_agents=("helper",),
                    graph=_Graph,
                ),
            )
        },
    )
    monkeypatch.setattr(settings, "llm_provider", None)
    monkeypatch.setattr(settings, "llm_model", None)
    monkeypatch.setattr(agents, "_pydantic_ai_installed", lambda: True)
    monkeypatch.setattr(agents, "runs_provider", lambda: _Runs([]))
    monkeypatch.setattr(agents, "sample_runs", {})
    monkeypatch.setattr(agents, "_running", set())
    _sign_in(monkeypatch, "agents")


def _sign_in(monkeypatch: pytest.MonkeyPatch, *permissions: str) -> None:
    """The gate's contract: a session only for a holder of the asked key."""

    async def require_auth(*, page_key: str) -> AdminSessionDTO | None:
        if page_key not in permissions:
            return None
        return AdminSessionDTO(
            user_id=1, username="operator", permissions=list(permissions)
        )

    monkeypatch.setattr(agents, "require_auth", require_auth)


async def _open(client) -> None:
    with client:
        await agents.agents_page()


def _texts(client) -> list[str]:
    return [
        element.text
        for element in client.elements.values()
        if isinstance(element, (ui.label, ui.link, ui.badge))
    ]


def _of(client, kind: type) -> list:
    return [e for e in client.elements.values() if isinstance(e, kind)]


# ── Catalog ────────────────────────────────────────────────────────────────


async def test_refused_session_renders_nothing(monkeypatch, client):
    _sign_in(monkeypatch, "ai_usage", "prompts")
    before = len(client.elements)

    await _open(client)

    assert len(client.elements) == before


async def test_catalog_lists_agents_and_draws_the_diagram_from_the_graph(client):
    await _open(client)

    texts = _texts(client)
    assert {"flow", "Runs the flow.", "fp", "helper", "Helps.", "hp"} <= set(texts)
    assert texts.count("Workflow") == 1
    assert [m.content for m in _of(client, ui.mermaid)] == [_Graph().render()]


async def test_model_is_read_from_settings_at_render_time(monkeypatch, client):
    await _open(client)
    assert _texts(client).count("Stub (no LLM)") == 2

    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_model", "gpt-x")
    await _open(client)
    assert _texts(client).count("openai:gpt-x") == 2


@pytest.mark.parametrize(
    "permissions, targets",
    [
        (("agents",), []),
        (("agents", "prompts"), ["/admin/prompts", "/admin/prompts"]),
    ],
)
async def test_prompt_names_link_only_for_an_operator_who_can_follow_them(
    monkeypatch, client, permissions, targets
):
    _sign_in(monkeypatch, *permissions)

    await _open(client)

    assert [link._props["href"] for link in _of(client, ui.link)] == targets  # noqa: SLF001
    assert {"fp", "hp"} <= set(_texts(client))


async def test_page_opens_without_pydantic_ai(monkeypatch, client):
    def unimportable() -> Any:
        raise ImportError("pydantic_graph")

    monkeypatch.setattr(agents, "_pydantic_ai_installed", lambda: False)
    monkeypatch.setitem(
        registry._REGISTRY,  # noqa: SLF001
        "flow",
        AgentSpec(name="flow", description="Runs the flow.", graph=unimportable),
    )
    monkeypatch.setattr(agents, "sample_runs", {"flow": _sample()})

    await _open(client)

    assert _texts(client).count("Not runnable here") == 2
    assert _of(client, ui.mermaid) == []
    (button,) = [b for b in _of(client, ui.button) if b.text == "Run sample"]
    assert button.enabled is False  # NiceGUI drops its events on the server


@pytest.mark.parametrize("model, billed", [(None, False), ("gpt-x", True)])
async def test_sample_says_whether_it_calls_a_real_llm(
    monkeypatch, client, model, billed
):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_model", model)
    monkeypatch.setattr(agents, "sample_runs", {"flow": _sample()})

    await _open(client)

    (notice,) = [text for text in _texts(client) if text.startswith("Asks ")]
    assert "“fixed question”" in notice
    assert ("may bill" in notice) is billed
    assert ("No LLM is called" in notice) is not billed


# ── Recent runs ────────────────────────────────────────────────────────────


async def test_recent_runs_send_only_what_identifies_a_run(monkeypatch, client):
    """`agents` does not grant `ai_usage`, so its data must not reach the browser."""
    runs = _Runs(
        [make_ai_usage_dto(call_id="call-secret", status="error", error_code="E_X")]
    )
    monkeypatch.setattr(agents, "runs_provider", lambda: runs)

    await _open(client)

    (grid,) = _of(client, ui.aggrid)
    (row,) = grid.options["rowData"]
    assert set(row) == {"started", "agent", "status", "duration_ms", "request_id"}
    assert row["agent"] == "classification"
    assert row["request_id"] == "req-1"
    assert runs.limits == [10]
    # A run is opened by its request ID, not by selecting its row.
    assert "rowSelection" not in grid.options


@pytest.mark.parametrize(
    "permissions, wired, linked",
    [
        (("agents",), True, False),
        (("agents", "ai_usage"), True, True),
        (("agents", "ai_usage"), False, False),
    ],
)
async def test_runs_link_to_the_call_tree_only_for_who_can_open_it(
    monkeypatch, client, permissions, wired, linked
):
    _sign_in(monkeypatch, *permissions)
    monkeypatch.setattr(agents, "runs_provider", lambda: _Runs([make_ai_usage_dto()]))
    monkeypatch.setattr(
        agents, "call_tree_path", (lambda rid: f"/tree/{rid}") if wired else None
    )

    await _open(client)

    (grid,) = _of(client, ui.aggrid)
    styled = [c["field"] for c in grid.options["columnDefs"] if "cellClassRules" in c]
    assert styled == (["request_id"] if linked else [])
    clickable = [
        listener
        for listener in grid._event_listeners.values()  # noqa: SLF001
        if listener.type == "cellClicked"
    ]
    assert bool(clickable) is linked


async def test_run_without_a_request_id_shows_a_dash_instead_of_a_link(
    monkeypatch, client
):
    runs = _Runs([make_ai_usage_dto(request_id=None)])
    monkeypatch.setattr(agents, "runs_provider", lambda: runs)

    await _open(client)

    (grid,) = _of(client, ui.aggrid)
    # The empty value is what keeps the cell from being a link.
    assert grid.options["rowData"][0]["request_id"] is None
    (column,) = [c for c in grid.options["columnDefs"] if c["field"] == "request_id"]
    assert column["valueFormatter"] == "value || '—'"


async def test_unreadable_ledger_leaves_the_catalog(monkeypatch, client):
    reported: list[str] = []

    async def handle(exc: Exception, context: str = "", critical: bool = False) -> None:
        reported.append(context)

    monkeypatch.setattr(AdminErrorHandler, "handle", handle)
    monkeypatch.setattr(agents, "runs_provider", lambda: _Runs(RuntimeError("db")))

    await _open(client)

    assert {"flow", "helper", "Recent runs are unavailable."} <= set(_texts(client))
    assert reported == ["agents_recent_runs"]


# ── Run sample ─────────────────────────────────────────────────────────────


def _sample(run: Callable[[str], Awaitable[object]] | None = None) -> agents.SampleRun:
    async def nothing(question: str) -> None: ...

    return agents.SampleRun(question="fixed question", run=run or nothing)


class _Refresh:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


def _button(client) -> ui.button:
    with client:
        return ui.button()


async def _click(
    client,
    sample: agents.SampleRun,
    refresh: _Refresh,
    button: ui.button | None = None,
) -> None:
    with client:
        await agents._run_sample(  # noqa: SLF001
            "flow", sample, button or _button(client), refresh
        )


@pytest.fixture
def audit(monkeypatch) -> _Audit:
    audit = _Audit()
    monkeypatch.setattr(agents, "get_audit_logger", lambda: audit)
    return audit


@pytest.fixture
def toasts(monkeypatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(ui, "notify", lambda message, **_: shown.append(message))
    return shown


async def test_each_run_has_its_own_request_id_shared_with_the_audit_entry(
    client, audit, toasts
):
    seen: list[tuple[str, str | None, str | None]] = []

    async def run(question: str) -> None:
        bound = structlog.contextvars.get_contextvars().get("request_id")
        seen.append((question, bound, correlation_id.get()))

    refresh = _Refresh()
    button = _button(client)
    outside = structlog.contextvars.get_contextvars(), correlation_id.get()
    for _ in range(2):
        await _click(client, _sample(run), refresh, button)

    ids = [request_id for _, request_id, _ in seen]
    assert all(ids) and len(set(ids)) == 2
    assert seen == [("fixed question", i, i) for i in ids]
    assert (structlog.contextvars.get_contextvars(), correlation_id.get()) == outside
    assert audit.entries == [
        {
            "action": AdminAction.AGENT_SAMPLE_RUN,
            "domain": "agents",
            "record_id": "flow",
            "result": AuditResult.SUCCESS,
            "failure_reason": None,
            "correlation_id": i,
        }
        for i in ids
    ]
    assert refresh.calls == 2
    assert all(str(i) in toast for i, toast in zip(ids, toasts, strict=True))


class _ProviderDown(BaseCustomException):
    def __init__(self) -> None:
        super().__init__(status_code=503, message="secret", error_code="LLM_DOWN")


@pytest.mark.parametrize(
    "error, code",
    [(RuntimeError("secret"), "RuntimeError"), (_ProviderDown(), "LLM_DOWN")],
)
async def test_failed_run_is_audited_by_code_and_frees_the_button(
    client, audit, toasts, error, code
):
    async def run(question: str) -> None:
        raise error

    refresh = _Refresh()
    for _ in range(2):  # the second proves the first released the agent
        await _click(client, _sample(run), refresh)

    assert [e["result"] for e in audit.entries] == [AuditResult.FAILURE] * 2
    assert [e["failure_reason"] for e in audit.entries] == [code] * 2
    assert not any("secret" in toast for toast in toasts)
    assert refresh.calls == 2


async def test_run_is_refused_and_audited_after_the_permission_is_revoked(
    monkeypatch, client, audit, toasts
):
    async def run(question: str) -> None:
        raise AssertionError("must not run")

    _sign_in(monkeypatch, "ai_usage")
    refresh = _Refresh()

    await _click(client, _sample(run), refresh)

    (entry,) = audit.entries
    assert entry["result"] == AuditResult.FAILURE
    assert entry["failure_reason"] == "PERMISSION_DENIED"
    assert refresh.calls == 0


async def test_overlapping_clicks_run_once(client, audit, toasts):
    release = asyncio.Event()
    started: list[str] = []

    async def run(question: str) -> None:
        started.append(question)
        await release.wait()

    async def click() -> None:
        # Separate buttons: two tabs of the same page.
        await _click(client, _sample(run), _Refresh())

    first = asyncio.create_task(click())
    await asyncio.sleep(0)
    # Without the guard this click would wait for the release below, forever.
    await asyncio.wait_for(click(), timeout=5)
    assert toasts == ["A sample run of flow is already in progress."]

    release.set()
    await first
    assert started == ["fixed question"]
    assert len(audit.entries) == 1


async def test_leaving_the_page_keeps_the_audit_entry(client, audit, toasts):
    button = _button(client)

    async def run(question: str) -> None:
        button.delete()

    refresh = _Refresh()
    await _click(client, _sample(run), refresh, button)

    assert [e["result"] for e in audit.entries] == [AuditResult.SUCCESS]
    assert toasts == [] and refresh.calls == 0


# ── Navigation ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("permissions, shown", [(["agents"], True), (["user"], False)])
def test_nav_entry_follows_the_permission(client, permissions, shown):
    session = AdminSessionDTO(user_id=1, username="operator", permissions=permissions)
    with client:
        admin_layout([], current_domain="agents", session=session)

    entries = [label for label in _of(client, ui.label) if label.text == "Agents"]
    assert bool(entries) is shown
    if shown:
        assert AdminClasses.NAV_ACTIVE in entries[0].classes
