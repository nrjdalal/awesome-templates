"""Settings of the MCP server process (#18, ADR 068)."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from tests.unit._core.test_config import _create_settings, _make_safe_env

_HOSTS = '["mcp.example.com"]'


def _settings(env: dict[str, str]):
    with patch.dict(os.environ, env, clear=True):
        return _create_settings()


def test_the_server_is_off_and_local_by_default():
    settings = _settings(_make_safe_env())
    assert settings.mcp_enabled is False
    assert (settings.mcp_host, settings.mcp_port) == ("127.0.0.1", 8002)
    assert settings.mcp_allowed_hosts == settings.mcp_allowed_origins == []


@pytest.mark.parametrize("env_name", ["stg", "prod"])
def test_strict_environments_must_name_their_hosts(env_name: str):
    env = _make_safe_env(env_name) | {"MCP_ENABLED": "true"}
    with pytest.raises(ValidationError, match="requires MCP_ALLOWED_HOSTS"):
        _settings(env)
    assert _settings(env | {"MCP_ALLOWED_HOSTS": _HOSTS}).mcp_enabled


@pytest.mark.parametrize("name", ["MCP_ALLOWED_HOSTS", "MCP_ALLOWED_ORIGINS"])
@pytest.mark.parametrize("env_name", ["local", "prod"])
def test_a_wildcard_is_rejected_everywhere(env_name: str, name: str):
    with pytest.raises(ValidationError, match="must not contain"):
        _settings(_make_safe_env(env_name) | {name: '["*"]'})


def test_enabling_it_needs_the_api_servers_secret():
    env = _make_safe_env("local") | {"MCP_ENABLED": "true"}
    assert _settings(env).mcp_enabled
    del env["JWT_SECRET_KEY"]
    with pytest.raises(ValidationError, match="requires JWT_SECRET_KEY"):
        _settings(env)
