"""The admin behind a proxy that strips ``/api`` (#448).

Such a proxy hands the app ``/_nicegui/...`` while ``root_path`` still says
``/api``. The requests below are what the app receives from it, next to the ones
it receives from a direct visitor.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import __version__  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

_ASSET = f"/_nicegui/{__version__}/static/nicegui.css"
_SOCKET = "/_nicegui_ws/socket.io/?EIO=4&transport="


@pytest.fixture(scope="module")
def client():
    from src._apps.server.app import app

    return TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_admin_assets_are_served(client, prefix):
    assert client.get(f"{prefix}{_ASSET}").status_code == 200


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_the_admin_socket_connects(client, prefix):
    assert client.get(f"{prefix}{_SOCKET}polling").status_code == 200
    # websocket_connect ignores base_url ("testserver" is not an allowed host)
    # and does not send the Upgrade header engine.io asks for.
    with client.websocket_connect(
        f"ws://127.0.0.1{prefix}{_SOCKET}websocket", headers={"upgrade": "websocket"}
    ) as socket:
        assert '"sid"' in socket.receive_text()


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize(
    ("sent", "location", "arrives"),
    [
        ("/admin", "./admin/", "/admin/"),
        ("/admin/user/", "../user", "/admin/user"),
        ("/admin/user/?search=a%26b+c", "../user?search=a%26b+c", "/admin/user"),
    ],
)
def test_a_slash_redirect_keeps_whatever_prefix_the_visitor_used(
    client, prefix, sent, location, arrives
):
    response = client.get(f"{prefix}{sent}")

    assert response.status_code == 307
    assert response.headers["location"] == location
    followed = response.url.join(location)
    assert followed.path == f"{prefix}{arrives}"
    assert followed.host == "127.0.0.1"


@pytest.mark.parametrize(
    "path",
    [
        "//evil.example/",
        "/admin//evil.example",
        "/admin//evil.example/",
        "/admin/\\evil.example/",
        "/admin/%5C%5Cevil.example/",
        "/admin/%2F%2Fevil.example/",
        "/admin/user/%2F%2Fevil.example/",
        "/admin/%2e%2e//evil.example/",
        "/api/admin//evil.example/",
        # This one does redirect: it matches the record page with a slash added.
        "/admin/user/%5Cevil.example/",
    ],
)
def test_no_redirect_leaves_the_host(client, path):
    # A full URL, so the client does not read "//evil.example" as a host.
    response = client.get(f"http://127.0.0.1{path}")

    location = response.headers.get("location")
    if location is not None:
        assert location.startswith(("./", "../")), location
        assert response.url.join(location).host == "127.0.0.1", location


def test_the_api_keeps_its_addresses(client):
    for prefix in ("", "/api"):
        assert client.get(f"{prefix}/health").status_code == 200
    assert client.get("/api/openapi.json").json()["servers"] == [{"url": "/api"}]


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize(
    ("sent", "destination"),
    [
        # A relative "../user%2F" would be another page, or the request itself.
        ("/admin/user%2F", "/admin/user"),
        ("/admin%2Fuser%2F", "/admin/user"),
        # These would arrive, but at the encoded address instead of the plain one.
        ("/admin%2Fuser/", "/admin/user"),
        ("/admin/docs%2Fquery/", "/admin/docs/query"),
        ("/admin/%75ser/", "/admin/user"),
        ("/admin/user/%31/", "/admin/user/1"),
    ],
)
def test_an_unusually_encoded_path_keeps_the_routers_redirect(
    client, prefix, sent, destination
):
    response = client.get(f"{prefix}{sent}")

    assert response.status_code == 307
    assert response.headers["location"] == f"http://127.0.0.1{prefix}{destination}"
