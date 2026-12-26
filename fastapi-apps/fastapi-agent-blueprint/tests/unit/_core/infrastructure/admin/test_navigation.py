"""Admin navigation stays under the prefix the visitor came through (#448 D12).

``root_path="/api"`` makes NiceGUI prefix every URL that starts with "/", so a
direct visit to ``/admin/...`` was sent to ``/api/admin/...``. ``navigation``
emits relative URLs instead; these tests resolve them the way a browser does.
"""

from __future__ import annotations

import ast
import pathlib
from urllib.parse import quote, urljoin

import pytest

_SRC = pathlib.Path(__file__).resolve().parents[5]
_HELPER = _SRC / "src/_core/infrastructure/admin/navigation.py"

# The page the visitor is on, and the places the UI can send them.
_CURRENT = [
    "/admin/",
    "/admin",
    "/admin/user",
    "/admin/user/1",
    "/admin/user/",
    "/admin/ai_usage/request/a%2Fb%3Fc%23d%20%25",
    "/admin/ai_usage/request/literal/sla/shes",
]
_TARGETS = [
    "/admin/",
    "/admin/login",
    "/admin/user/1",
    "/admin/user?page=2&search=a/b",
    f"/admin/ai_usage/request/{quote('a/b?c#d %', safe='')}",
]


def _admin_files() -> list[pathlib.Path]:
    roots = [_SRC / "src/_apps/admin", _SRC / "src/_core/infrastructure/admin"]
    for base in (_SRC / "src", _SRC / "examples"):
        roots += base.glob("**/interface/admin")
    return sorted(
        path for root in roots for path in root.rglob("*.py") if path != _HELPER
    )


def _bypasses(source: str) -> list[str]:
    """Ways of sending the browser somewhere without going through the helper.

    References count, not only calls, so ``partial(ui.navigate.to, ...)`` and
    ``go = ui.navigate.to`` are found too.
    """
    tree = ast.parse(source)
    found: list[str] = []
    allowed: set[int] = set()
    for node in ast.walk(tree):
        # ``back``/``forward``/``reload`` carry no address.
        if isinstance(node, ast.Attribute) and node.attr in (
            "back",
            "forward",
            "reload",
        ):
            allowed.add(id(node.value))
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "ui.link":
            target = ast.unparse(node.args[1]) if len(node.args) > 1 else ""
            if target.startswith(("'http://", "'https://")):
                allowed.add(id(node.func))

    for node in ast.walk(tree):
        if id(node) in allowed:
            continue
        if isinstance(node, ast.Attribute):
            name = ast.unparse(node)
            if name in ("ui.navigate", "ui.link", "ui.open") or name.endswith(
                ("navigate.to", "client.open")
            ):
                found.append(f"{node.lineno}: {name}")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
            "nicegui"
        ):
            for alias in node.names:
                renamed_ui = alias.name == "ui" and alias.asname not in (None, "ui")
                if alias.name in ("navigate", "link", "Link") or renamed_ui:
                    found.append(f"{node.lineno}: import of {alias.name}")
        elif isinstance(node, ast.Name) and node.id == "RedirectResponse":
            found.append(f"{node.lineno}: RedirectResponse")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "href=" in node.value:
                found.append(f"{node.lineno}: href in a string")
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith(
            "run_javascript"
        ):
            script = ast.unparse(node.args[0]) if node.args else ""
            if "location" in script or "history." in script:
                found.append(f"{node.lineno}: run_javascript moving the page")
    return found


@pytest.mark.parametrize(
    "source",
    [
        "ui.navigate.to('/admin/')",
        "partial(ui.navigate.to, path)",
        "ui.link('x', '/admin/user')",
        "ui.run_javascript('window.location.href = 1')",
        "ui.run_javascript('history.pushState({}, 0, 1)')",
        "go = ui.navigate.to",
        "nav = ui.navigate",
        "make = ui.link",
        "ui.navigate.history.push('/admin/x')",
        "from nicegui.functions.navigate import navigate",
        "from nicegui import ui as screen",
        "element.props('href=/admin/user')",
    ],
)
def test_the_guard_catches_a_bypass(source):
    assert _bypasses(source)


def test_the_guard_allows_an_external_link_and_history_back():
    assert not _bypasses("ui.link('docs', 'https://example.com'); ui.navigate.back()")


def test_admin_code_navigates_only_through_the_helper():
    files = _admin_files()
    assert len(files) > 20

    found = {
        str(path.relative_to(_SRC)): hits
        for path in files
        if (hits := _bypasses(path.read_text()))
    }
    assert not found, (
        "Use navigate_to() / link() from "
        f"src._core.infrastructure.admin.navigation: {found}"
    )


@pytest.fixture
def on_page(monkeypatch):
    """Pretend the current client was served from ``raw_path``."""
    pytest.importorskip("nicegui")
    from src._core.infrastructure.admin import navigation

    def set_path(raw_path: str | None):
        monkeypatch.setattr(navigation, "_current_path", lambda: raw_path)
        return navigation

    return set_path


# "" is a direct visit; "/api" is a visit that reaches the server with its
# prefix, so the request path carries it too.
@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize("current", _CURRENT)
@pytest.mark.parametrize("target", _TARGETS)
def test_url_resolves_under_the_visitors_prefix(on_page, prefix, current, target):
    url = on_page(prefix + current).admin_url(target)

    assert not url.startswith("/")  # NiceGUI would prefix it
    assert urljoin(f"http://h{prefix}{current}", url) == f"http://h{prefix}{target}"


@pytest.mark.parametrize("current", _CURRENT)
def test_url_resolves_behind_a_proxy_that_strips_the_prefix(on_page, current):
    # The server sees no prefix; the browser's address still has it.
    url = on_page(current).admin_url("/admin/user/1")

    assert urljoin(f"http://h/ops{current}", url) == "http://h/ops/admin/user/1"


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/admin/",
        "//evil.example/admin/",
        "javascript:alert(1)",
        "/administrator",
        "/v1/user",
        "admin/user",
        "",
        "/admin/../v1/user",
        "/admin/user/..",
        "/admin/%2E%2e/v1",
        "/admin/.\t./v1",
        "/admin\\..\\v1",
        "/admin/\\evil.example",
        # A "#" or an outer space ends the segment for the browser, not for us.
        "/admin/..#x",
        "/admin/.. ",
        "/admin/user#top",
        "/admin/user ",
    ],
)
def test_only_admin_paths_are_accepted(on_page, target):
    with pytest.raises(ValueError, match="admin path"):
        on_page("/admin/").admin_url(target)


@pytest.mark.parametrize(
    "target", ["/admin//evil.example", "/admin///x", "/admin/a:b", "/admin/x?u=//evil"]
)
@pytest.mark.parametrize("current", ["/admin/", "/admin/user/1"])
def test_url_can_never_leave_the_origin(on_page, current, target):
    url = on_page(current).admin_url(target)

    assert url.startswith(("./", "../"))
    assert urljoin(f"http://h{current}", url).startswith("http://h/admin/")


def test_path_is_unchanged_without_a_page_request():
    pytest.importorskip("nicegui")
    from src._core.infrastructure.admin.navigation import admin_url

    assert admin_url("/admin/user") == "/admin/user"


@pytest.mark.parametrize("scope", [{}, {"raw_path": b""}, {"path": "/admin/user/a/b"}])
def test_an_asgi_server_without_raw_path_gets_the_absolute_path(monkeypatch, scope):
    pytest.importorskip("nicegui")
    from types import SimpleNamespace

    from src._core.infrastructure.admin import navigation

    client = SimpleNamespace(request=SimpleNamespace(scope=scope))
    monkeypatch.setattr(navigation, "context", SimpleNamespace(client=client))

    assert navigation.admin_url("/admin/login") == "/admin/login"


def test_a_refused_path_keeps_the_page_and_says_so(on_page, monkeypatch):
    navigation = on_page("/admin/user")
    from nicegui import ui
    from nicegui.client import Client
    from nicegui.page import page as Page

    visited: list[str] = []
    notices: list[str] = []
    monkeypatch.setattr(ui.navigate, "to", visited.append)
    monkeypatch.setattr(ui, "notify", lambda message, **_: notices.append(message))

    with Client(Page("/_navigation_refusal_test")):
        navigation.navigate_to("//evil.example")
        element = navigation.link("Users", "/administrator")

    assert visited == []
    assert notices == ["That page cannot be opened."]
    assert isinstance(element, ui.label) and element.text == "Users"


@pytest.mark.parametrize(
    "request_id", ["a#b", " padded ", "trailing space ", "..#x", "a/.. "]
)
def test_a_quoted_request_id_with_those_characters_still_opens(on_page, request_id):
    pytest.importorskip("pydantic")
    from src.ai_usage.interface.admin.pages.ai_usage_rendering import call_tree_path

    url = on_page("/admin/ai_usage").admin_url(call_tree_path(request_id))

    assert url == f"./ai_usage/request/{quote(request_id, safe='')}"


def test_the_refusal_log_leaves_the_query_out(on_page):
    navigation = on_page("/admin/user")
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        navigation._log_refusal("/administrator?search=alice@example.com")

    assert logs == [
        {
            "event": "admin_navigation_refused",
            "route": "/administrator",
            "log_level": "error",
        }
    ]


def test_navigate_to_and_link_send_the_relative_url(on_page, monkeypatch):
    navigation = on_page("/admin/user/1")
    from nicegui import ui
    from nicegui.client import Client
    from nicegui.page import page as Page

    visited: list[str] = []
    monkeypatch.setattr(ui.navigate, "to", visited.append)

    with Client(Page("/_navigation_test")):
        navigation.navigate_to("/admin/login")
        element = navigation.link("Users", "/admin/user")

    assert visited == ["../login"]
    assert element._props["href"] == "../user"
