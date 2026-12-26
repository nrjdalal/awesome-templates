"""Agent catalog page (#456, ADR 067).

Shows what the code declares and what the ledger recorded:

- one card per ``register_agent`` call, with the model from settings, the prompts
  and the sub-agents; a workflow agent also shows its diagram, rendered from the
  graph that runs;
- the latest runs.

Nothing here is editable. The one action, "Run sample", asks a question fixed in
code. It re-checks the permission, is audited, and spends tokens where an LLM is
configured, so the card says so.

The catalog must open without the ``pydantic-ai`` extra. The registry is complete
without it; only the diagram and the sample run are unavailable.

Recent runs are readable with ``agents`` alone (ADR 067 Decision 5), so this page
sends only what identifies a run. Tokens, cost, tenant, model and error codes stay
behind the ``ai_usage`` permission. An operator who holds it too gets a link from
each run to its call tree (#457).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.util import find_spec
from typing import TYPE_CHECKING, Any, Protocol
from uuid import uuid4

import structlog
from asgi_correlation_id import correlation_id
from nicegui import ui

from src._core.config import settings
from src._core.infrastructure.admin import components as c
from src._core.infrastructure.admin.audit import AdminAction, AuditResult
from src._core.infrastructure.admin.audit.logger import get_audit_logger
from src._core.infrastructure.admin.auth import require_auth
from src._core.infrastructure.admin.base_admin_page import BaseAdminPage
from src._core.infrastructure.admin.error_handler import (
    AdminErrorHandler,
    admin_error_boundary,
)
from src._core.infrastructure.admin.layout import admin_layout, button_loading
from src._core.infrastructure.admin.theme import EMPTY_DISPLAY, AdminClasses
from src._core.infrastructure.agent.registry import AgentSpec, registered_agents

if TYPE_CHECKING:
    # Types only: a fork without the ledger domain keeps the catalog.
    from src.ai_usage.domain.dtos.ai_usage_dto import AiUsageDTO

_PAGE_KEY = "agents"
_RECENT_RUNS_LIMIT = 10


class _RunsReader(Protocol):
    async def get_recent_top_level_calls(self, *, limit: int) -> list[AiUsageDTO]: ...


@dataclass(frozen=True, slots=True)
class SampleRun:
    """A question fixed in code and the workflow entry point that answers it."""

    question: str
    run: Callable[[str], Awaitable[object]]


# Set by ``src/_apps/admin/bootstrap.py``.
page_configs: list[BaseAdminPage] = []
runs_provider: Callable[[], _RunsReader] | None = None
call_tree_path: Callable[[str], str] | None = None
sample_runs: dict[str, SampleRun] = {}

# Agents with a sample in progress in this process. The disabled button is not
# enough: a second click can arrive before the browser has drawn it, and another
# tab has a button of its own.
_running: set[str] = set()


@ui.page("/admin/agents")
@admin_error_boundary(context="agents")
async def agents_page() -> None:
    session = await require_auth(page_key=_PAGE_KEY)
    if session is None:
        return

    admin_layout(page_configs, current_domain="agents", session=session)
    c.page_header(
        "Agents",
        subtitle="Agents and workflows as defined in code, and their latest runs.",
    )

    runnable = _pydantic_ai_installed()
    link_prompts = "prompts" in session.permissions
    specs = sorted(registered_agents().values(), key=lambda spec: spec.name)
    workflows = [spec for spec in specs if spec.graph is not None]
    single_agents = [spec for spec in specs if spec.graph is None]

    # Assigned once the section exists; the cards above it only call it later.
    runs_holder: ui.column

    # Without the permission the link would only bounce to the dashboard.
    link_runs = "ai_usage" in session.permissions

    async def refresh_runs() -> None:
        await _render_recent_runs(runs_holder, link_runs=link_runs)

    if not specs:
        with c.empty_state("hub"):
            ui.label("No agent is registered.")
    for spec in workflows:
        with c.card(classes="w-full"):
            with ui.element().classes("w-full grid gap-4 lg:grid-cols-2"):
                with ui.column().classes("min-w-0"):
                    _agent_details(spec, runnable=runnable, link_prompts=link_prompts)
                    sample = sample_runs.get(spec.name)
                    if sample is not None:
                        _sample_controls(
                            spec.name, sample, runnable=runnable, refresh=refresh_runs
                        )
                with ui.column().classes("min-w-0"):
                    _diagram(spec, runnable=runnable)
    if single_agents:
        with ui.element().classes("w-full grid gap-4 lg:grid-cols-3"):
            for spec in single_agents:
                with c.card(classes="min-w-0"):
                    _agent_details(spec, runnable=runnable, link_prompts=link_prompts)

    with c.section("Recent runs"):
        ui.label(
            f"The last {_RECENT_RUNS_LIMIT} runs. Calls made by sub-agents inside a "
            "run are not listed."
        ).classes(f"text-caption {AdminClasses.MUTED}")
        runs_holder = ui.column().classes("w-full")
    await refresh_runs()


def _pydantic_ai_installed() -> bool:
    return find_spec("pydantic_ai") is not None


def _agent_details(spec: AgentSpec, *, runnable: bool, link_prompts: bool) -> None:
    with ui.row().classes("items-center q-gutter-sm"):
        ui.label(spec.name).classes("text-h6 wrap-anywhere")
        if spec.graph is not None:
            ui.badge("Workflow").props("outline color=primary")
        if not runnable:
            ui.badge("Not runnable here").props("color=warning")
    ui.label(spec.description)
    c.field_row("Model", settings.llm_model_name or "Stub (no LLM)")
    c.field_row(
        "Prompts",
        ", ".join(spec.prompt_names) or EMPTY_DISPLAY,
        is_empty=not spec.prompt_names,
        # Without the permission the link would only bounce to the dashboard.
        link_to="/admin/prompts" if link_prompts and spec.prompt_names else None,
    )
    c.field_row(
        "Sub-agents",
        ", ".join(spec.sub_agents) or EMPTY_DISPLAY,
        is_empty=not spec.sub_agents,
    )


def _diagram(spec: AgentSpec, *, runnable: bool) -> None:
    """The Mermaid source comes from the graph object, never from stored text."""
    if spec.graph is None:
        return
    if not runnable:
        ui.label(
            "The diagram needs the pydantic-ai package, which is not installed on "
            "this server."
        ).classes(AdminClasses.MUTED)
        return
    diagram = ui.mermaid(spec.graph().render())
    diagram.classes(f"w-full {AdminClasses.DIAGRAM}")
    diagram.props["role"] = "img"
    diagram.props["aria-label"] = f"Workflow diagram of {spec.name}"


def _sample_controls(
    name: str,
    sample: SampleRun,
    *,
    runnable: bool,
    refresh: Callable[[], Awaitable[None]],
) -> None:
    button = ui.button("Run sample", icon="play_arrow").props("color=primary")
    button.on_click(lambda: _run_sample(name, sample, button, refresh))
    if not runnable:
        button.disable()
        notice = "Needs the pydantic-ai package, which is not installed on this server."
    elif settings.llm_model_name:
        notice = (
            f"Makes real calls to {settings.llm_model_name}, which your provider may "
            "bill."
        )
    else:
        notice = "Runs on the stub model. No LLM is called."
    ui.label(f"Asks “{sample.question}” {notice}").classes(
        f"text-caption {AdminClasses.MUTED}"
    )


@contextmanager
def _new_request_id() -> Iterator[str]:
    """Give the enclosed work a request ID of its own.

    A click arrives over the page's websocket, so there is no HTTP request to take
    one from: the ledger would store none, and the calls of one run could not be
    found together. The ledger reads the structlog value and the audit log the
    correlation ID, so one value in both links the audit entry to the run.
    """
    request_id = uuid4().hex
    token = correlation_id.set(request_id)
    try:
        with structlog.contextvars.bound_contextvars(request_id=request_id):
            yield request_id
    finally:
        correlation_id.reset(token)


async def _run_sample(
    name: str,
    sample: SampleRun,
    button: Any,
    refresh: Callable[[], Awaitable[None]],
) -> None:
    # Checked again here because the page can outlive the permission.
    session = await require_auth(page_key=_PAGE_KEY)
    if session is None:
        await _audit_sample(name, failure_reason="PERMISSION_DENIED")
        return
    # No await between the check and the add, so two clicks cannot both pass.
    if name in _running:
        c.toast_warning(f"A sample run of {name} is already in progress.")
        return
    _running.add(name)
    failure: Exception | None = None
    try:
        async with button_loading(button):
            with _new_request_id() as request_id:
                try:
                    await sample.run(sample.question)
                except Exception as exc:  # noqa: BLE001 - reported below
                    failure = exc
                # Before any UI call: the operator may have left the page.
                await _audit_sample(
                    name,
                    failure_reason=_failure_code(failure) if failure else None,
                )
    finally:
        _running.discard(name)

    if button.is_deleted:
        # The operator left the page, so there is nothing left to draw on.
        if failure is not None:
            AdminErrorHandler.log_error(failure, context="agents_sample_run")
        return
    if failure is not None:
        await c.report_error(failure, context="agents_sample_run")
    else:
        c.toast_success(f"Sample run finished. Request ID: {request_id}")
    # A failed run is in the ledger too.
    await refresh()


def _failure_code(exc: Exception) -> str:
    return getattr(exc, "error_code", None) or type(exc).__name__


async def _audit_sample(name: str, *, failure_reason: str | None) -> None:
    await get_audit_logger().log(
        action=AdminAction.AGENT_SAMPLE_RUN,
        domain=_PAGE_KEY,
        record_id=name,
        result=AuditResult.FAILURE if failure_reason else AuditResult.SUCCESS,
        failure_reason=failure_reason,
    )


async def _render_recent_runs(holder: ui.column, *, link_runs: bool) -> None:
    if runs_provider is None:
        calls = None
    else:
        try:
            calls = await runs_provider().get_recent_top_level_calls(
                limit=_RECENT_RUNS_LIMIT
            )
        except Exception as exc:  # noqa: BLE001 - the catalog stays usable
            await c.report_error(exc, context="agents_recent_runs")
            calls = None

    holder.clear()
    with holder:
        if calls is None:
            ui.label("Recent runs are unavailable.").classes(AdminClasses.MUTED)
        elif not calls:
            ui.label("No runs recorded yet.").classes(AdminClasses.MUTED)
        else:
            c.data_grid(
                [
                    {"headerName": "Started (UTC)", "field": "started", "width": 180},
                    {"headerName": "Agent", "field": "agent"},
                    {"headerName": "Status", "field": "status", "width": 120},
                    {
                        "headerName": "Duration (ms)",
                        "field": "duration_ms",
                        "width": 140,
                    },
                    {
                        "headerName": "Request ID",
                        "field": "request_id",
                        "minWidth": 300,
                        "valueFormatter": f"value || '{EMPTY_DISPLAY}'",
                    },
                ],
                [_run_row(call) for call in calls],
                auto_height=True,
                link_columns=(
                    {"request_id": call_tree_path}
                    if link_runs and call_tree_path is not None
                    else None
                ),
                selection=None,
            )


def _run_row(call: AiUsageDTO) -> dict[str, Any]:
    """The only fields that leave the server — see the module docstring."""
    return {
        "started": call.occurred_at.isoformat(sep=" ", timespec="seconds"),
        "agent": call.agent_name,
        "status": call.status,
        "duration_ms": call.duration_ms,
        "request_id": call.request_id,
    }
