"""When the MCP process refuses to start (#18). Runs without the extra too."""

from __future__ import annotations

import importlib.util

import pytest

from src._apps.mcp import __main__ as runner
from src._core.config import settings


def test_it_is_off_by_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "mcp_enabled", False)
    with pytest.raises(SystemExit, match="MCP_ENABLED=true"):
        runner.main()


def test_a_missing_extra_is_explained(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "mcp_enabled", True)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    with pytest.raises(SystemExit, match="uv sync --extra mcp"):
        runner.main()


@pytest.mark.parametrize("env", ["stg", "prod", "PROD"])
def test_stdio_does_not_start_in_a_strict_environment(
    monkeypatch: pytest.MonkeyPatch, env: str
):
    _ready_for_stdio(monkeypatch)
    monkeypatch.setattr(settings, "env", env)
    with pytest.raises(SystemExit, match="does not start in"):
        runner.main(stdio=True)


def test_stdio_needs_a_user(monkeypatch: pytest.MonkeyPatch):
    _ready_for_stdio(monkeypatch)
    monkeypatch.setattr(settings, "mcp_stdio_user_id", None)
    with pytest.raises(SystemExit, match="MCP_STDIO_USER_ID"):
        runner.main(stdio=True)


def _ready_for_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(settings, "mcp_enabled", True)
    monkeypatch.setattr(settings, "env", "local")
    monkeypatch.setattr(settings, "mcp_stdio_user_id", 7)


def test_the_asgi_entry_point_is_off_by_default_too(monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("mcp")
    from src._apps.mcp.app import McpDisabledError, create_app

    monkeypatch.setattr(settings, "mcp_enabled", False)
    with pytest.raises(McpDisabledError):
        create_app()
