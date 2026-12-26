"""What AdminProxyPrefixMiddleware changes, and what it must leave alone (#448)."""

from __future__ import annotations

from typing import Any

import pytest

from src._core.infrastructure.admin.proxy_prefix import AdminProxyPrefixMiddleware


async def _run(
    scope: dict[str, Any], *, status: int = 307, location: str | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """The scope the inner app received, and the headers sent back."""
    seen: dict[str, Any] = {}
    sent: list[Any] = []

    async def inner(inner_scope, receive, send):
        seen.update(inner_scope)
        headers = [(b"location", location.encode())] if location else []
        await send(
            {"type": "http.response.start", "status": status, "headers": headers}
        )

    async def send(message):
        sent.append(message)

    async def receive():
        return {}

    await AdminProxyPrefixMiddleware(inner)(scope, receive, send)
    return seen, {k.decode(): v.decode() for k, v in sent[0]["headers"]}


def _scope(path: str, *, kind: str = "http", root: str = "/api") -> dict[str, Any]:
    return {
        "type": kind,
        "path": path,
        "raw_path": path.encode(),
        "root_path": root,
        "headers": [(b"host", b"app.test")],
    }


@pytest.mark.parametrize("kind", ["http", "websocket"])
@pytest.mark.parametrize(
    "path",
    ["/_nicegui", "/_nicegui/3/static/a.js", "/_nicegui_ws/socket.io/"],
)
async def test_a_bare_asset_request_gets_the_prefix_on_a_copy(kind, path):
    scope = _scope(path, kind=kind)

    seen, _ = await _run(scope)

    assert (seen["path"], seen["raw_path"]) == (f"/api{path}", f"/api{path}".encode())
    assert (scope["path"], scope["raw_path"]) == (path, path.encode())


@pytest.mark.parametrize(
    "path",
    [
        "/api/_nicegui/3/static/a.js",
        "/api/_nicegui_ws/socket.io/",
        "/_niceguix",
        "/_nicegui_wsx/a",
        "/x/_nicegui/a",
        "/v1/user",
    ],
)
async def test_other_paths_are_passed_on_as_they_are(path):
    seen, _ = await _run(_scope(path))

    assert (seen["path"], seen["raw_path"]) == (path, path.encode())


async def test_the_prefix_is_the_apps_root_path():
    seen, _ = await _run(_scope("/_nicegui/a", root="/console"))

    assert seen["path"] == "/console/_nicegui/a"


async def test_without_a_root_path_nothing_changes():
    seen, headers = await _run(
        _scope("/admin", root=""), location="http://app.test/admin/"
    )

    assert seen["path"] == "/admin"
    assert headers["location"] == "http://app.test/admin/"


@pytest.mark.parametrize(
    ("path", "location", "relative"),
    [
        ("/admin", "http://app.test/admin/", "./admin/"),
        ("/api/admin", "http://app.test/api/admin/", "./admin/"),
        ("/admin/user/", "http://app.test/admin/user?q=a%26b", "../user?q=a%26b"),
    ],
)
async def test_an_admin_slash_redirect_becomes_relative(path, location, relative):
    _, headers = await _run(_scope(path), location=location)

    assert headers["location"] == relative


@pytest.mark.parametrize(
    ("path", "status", "location"),
    [
        # not under /admin
        ("/administrator", 307, "http://app.test/administrator/"),
        ("/v1/user", 307, "http://app.test/v1/user/"),
        # not a 307
        ("/admin", 302, "http://app.test/admin/"),
        # another host
        ("/admin", 307, "http://evil.example/admin/"),
        # another destination
        ("/admin/user", 307, "http://app.test/admin/login"),
        ("/admin", 307, "/admin/"),
    ],
)
async def test_every_other_redirect_is_left_alone(path, status, location):
    _, headers = await _run(_scope(path), status=status, location=location)

    assert headers["location"] == location
