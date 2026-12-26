"""The call tree of one request, and the links to it from AI Usage (#457)."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import unquote

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402
from nicegui.client import Client  # noqa: E402
from nicegui.page import page as Page  # noqa: E402
from starlette.routing import compile_path  # noqa: E402

from src._core.infrastructure.admin.error_handler import (  # noqa: E402
    AdminErrorHandler,
)
from src.admin_identity.domain.dtos.admin_identity_dto import (  # noqa: E402
    AdminSessionDTO,
)
from src.ai_usage.domain.dtos.ai_usage_dto import (  # noqa: E402
    AiUsageCallNodeDTO,
    AiUsageCallTreeDTO,
)
from src.ai_usage.interface.admin.configs.ai_usage_admin_config import (  # noqa: E402
    ai_usage_admin_page,
)
from src.ai_usage.interface.admin.pages import ai_usage_page  # noqa: E402
from src.ai_usage.interface.admin.pages.ai_usage_rendering import (  # noqa: E402
    call_tree_path,
)
from tests.factories.ai_usage_factory import make_ai_usage_dto  # noqa: E402

_HOSTILE_ID = '<img src=x onerror=alert(1)>/../a?b=1&c#d%2F"é'


class _Service:
    def __init__(self, tree: AiUsageCallTreeDTO | Exception) -> None:
        self.tree = tree
        self.asked: list[tuple[str, int]] = []

    async def get_request_call_tree(
        self, *, request_id: str, limit: int
    ) -> AiUsageCallTreeDTO:
        self.asked.append((request_id, limit))
        if isinstance(self.tree, Exception):
            raise self.tree
        return self.tree


@pytest.fixture
def client():
    return Client(Page("/_ai_usage_request_test"))


def _sign_in(monkeypatch: pytest.MonkeyPatch, *permissions: str) -> None:
    """The gate's contract: a session only for a holder of the asked key."""

    async def require_auth(*, page_key: str) -> AdminSessionDTO | None:
        if page_key not in permissions:
            return None
        return AdminSessionDTO(
            user_id=1, username="operator", permissions=list(permissions)
        )

    monkeypatch.setattr(ai_usage_page, "require_auth", require_auth)


async def _open(
    monkeypatch, client, tree: AiUsageCallTreeDTO | Exception, request_id: str = "req-1"
) -> _Service:
    service = _Service(tree)
    monkeypatch.setattr(ai_usage_admin_page, "_service_provider", lambda: service)
    with client:
        await ai_usage_page.ai_usage_request_page(request_id)
    return service


def _texts(client) -> list[str]:
    return [e.text for e in client.elements.values() if isinstance(e, ui.label)]


def _grids(client) -> list[ui.aggrid]:
    return [e for e in client.elements.values() if isinstance(e, ui.aggrid)]


def _tree(*nodes: AiUsageCallNodeDTO, total: int | None = None) -> AiUsageCallTreeDTO:
    return AiUsageCallTreeDTO(
        nodes=list(nodes), total_calls=len(nodes) if total is None else total
    )


async def test_only_the_ai_usage_permission_opens_the_tree(monkeypatch, client):
    _sign_in(monkeypatch, "agents", "prompts")
    before = len(client.elements)

    service = await _open(monkeypatch, client, _tree())

    assert service.asked == []
    assert len(client.elements) == before


async def test_tree_shows_each_call_and_sends_nothing_else(monkeypatch, client):
    _sign_in(monkeypatch, "ai_usage")
    started = datetime(2026, 12, 26, 3, 0, 1, 5000)
    stored = make_ai_usage_dto(
        id=8,
        prompt_name="persona",
        prompt_version="v3",
        prompt_source="self",
        occurred_at=started,
    )
    in_code = make_ai_usage_dto(
        id=7,
        status="error",
        error_code="E_X",
        prompt_name="persona",
        prompt_source="inline",
        occurred_at=started,
    )
    orphan = make_ai_usage_dto(id=6, parent_call_id="gone", occurred_at=started)
    looped = make_ai_usage_dto(id=5, parent_call_id="call-1", occurred_at=started)

    await _open(
        monkeypatch,
        client,
        _tree(
            AiUsageCallNodeDTO(call=stored, depth=0),
            AiUsageCallNodeDTO(call=in_code, depth=2),
            AiUsageCallNodeDTO(call=orphan, depth=0, parent_link="missing"),
            AiUsageCallNodeDTO(call=looped, depth=0, parent_link="loop"),
        ),
    )

    (grid,) = _grids(client)
    common = {
        "tokens": 21,
        "duration_ms": 100,
        "started": "2026-12-26 03:00:01.005",
    }
    none = {"status": "ok", "prompt": "—", "prompt_version": "—"}
    assert grid.options["rowData"] == [
        {
            **common,
            "id": 8,
            "agent": "classification",
            "status": "ok",
            "prompt": "persona",
            "prompt_version": "v3",
        },
        {
            **common,
            "id": 7,
            "agent": "\u2003\u2003└ classification",
            "status": "error",
            "prompt": "persona",
            "prompt_version": "Code default",
        },
        {
            **common,
            **none,
            "id": 6,
            "agent": "classification (parent missing)",
        },
        {
            **common,
            **none,
            "id": 5,
            "agent": "classification (parent loop)",
        },
    ]
    notes = [text for text in _texts(client) if text.startswith("“Parent")]
    assert len(notes) == 2
    # Either one would tear children from their parents.
    assert grid.options["defaultColDef"]["sortable"] is False
    assert grid.options["defaultColDef"]["filter"] is False


async def test_calls_left_out_are_announced_with_the_total(monkeypatch, client):
    _sign_in(monkeypatch, "ai_usage")
    node = AiUsageCallNodeDTO(call=make_ai_usage_dto(), depth=0)

    service = await _open(monkeypatch, client, _tree(node, total=504))

    assert service.asked == [("req-1", 500)]
    (note,) = [text for text in _texts(client) if text.startswith("Showing")]
    assert "the latest 1 of 504 calls" in note
    assert not [text for text in _texts(client) if text.startswith("“Parent")]


async def test_unknown_request_id_says_so_and_is_shown_as_text(monkeypatch, client):
    _sign_in(monkeypatch, "ai_usage")

    await _open(monkeypatch, client, _tree(), request_id=_HOSTILE_ID)

    assert _grids(client) == []
    texts = _texts(client)
    assert "No agent call is recorded for this request ID." in texts
    assert _HOSTILE_ID in texts
    assert not [e for e in client.elements.values() if isinstance(e, ui.html)]


async def test_unreadable_ledger_is_reported(monkeypatch, client):
    _sign_in(monkeypatch, "ai_usage")
    reported: list[str] = []

    async def handle(exc: Exception, context: str = "", critical: bool = False) -> None:
        reported.append(context)

    monkeypatch.setattr(AdminErrorHandler, "handle", handle)

    await _open(monkeypatch, client, RuntimeError("db"))

    assert reported == ["ai_usage_request"]
    assert _grids(client) == []


@pytest.mark.parametrize("request_id", ["896dc6d469624cd1", _HOSTILE_ID])
def test_link_reaches_the_page_with_the_same_request_id(request_id):
    path = call_tree_path(request_id)
    assert not set(path) & set('<>?#" ')

    route = Client.page_routes[ai_usage_page.ai_usage_request_page]
    # A server matches the route on the decoded path.
    match = compile_path(route)[0].match(unquote(path))
    assert match is not None
    assert match["request_id"] == request_id


def test_list_links_the_request_id_and_nothing_else(client):
    with client:
        ai_usage_admin_page.render_grid([make_ai_usage_dto()])

    (grid,) = _grids(client)
    linked = [c["field"] for c in grid.options["columnDefs"] if "cellClassRules" in c]
    assert linked == ["request_id"]


@pytest.mark.parametrize(
    "request_id, targets",
    [("a/b", ["/admin/ai_usage/request/a%2Fb"]), (None, [])],
)
def test_detail_links_to_the_tree_when_there_is_a_request(client, request_id, targets):
    with client:
        ai_usage_admin_page.render_detail_card(make_ai_usage_dto(request_id=request_id))

    links = [e for e in client.elements.values() if isinstance(e, ui.link)]
    assert [link._props["href"] for link in links] == targets  # noqa: SLF001
