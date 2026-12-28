import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from src._core.exceptions.exception_handlers import http_exception_handler


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.exception_handler(StarletteHTTPException)(http_exception_handler)
    return app


def test_method_not_allowed_preserves_allow_header(app: FastAPI) -> None:
    @app.post("/login")
    async def login() -> None:
        pass

    response = TestClient(app).get("/login")

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json() == {
        "success": False,
        "message": "Method Not Allowed",
        "errorCode": "HTTP_405",
        "errorDetails": None,
    }


@pytest.mark.parametrize(
    ("status", "header", "value"),
    [(401, "WWW-Authenticate", "Bearer"), (429, "Retry-After", "60")],
)
def test_explicit_http_exception_headers(
    app: FastAPI, status: int, header: str, value: str
) -> None:
    @app.get("/")
    async def fail() -> None:
        raise HTTPException(status_code=status, headers={header: value})

    response = TestClient(app).get("/")

    assert response.status_code == status
    assert response.headers[header] == value
