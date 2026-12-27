"""A wrong method gets the API's 405, with the admin UI mounted too (#519)."""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from starlette.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def client():
    from src._apps.server.app import app

    return TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/auth/login"),
        ("GET", "/v1/classify"),
        ("PUT", "/v1/auth/login"),
        ("DELETE", "/health"),
    ],
)
def test_a_wrong_method_is_a_json_405(client, prefix, method, path):
    response = client.request(method, f"{prefix}{path}")

    assert response.status_code == 405
    assert response.json()["success"] is False


@pytest.mark.parametrize(
    ("path", "status"), [("/health", 200), ("/admin/login", 200), ("/admin", 307)]
)
def test_other_addresses_answer_as_before(client, path, status):
    assert client.get(path).status_code == status


def test_an_unknown_address_still_gets_the_admin_page(client):
    response = client.get("/v1/unknown")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
