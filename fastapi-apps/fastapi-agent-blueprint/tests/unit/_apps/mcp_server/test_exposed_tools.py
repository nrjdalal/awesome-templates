"""What the MCP server exposes, pinned (#18).

A change here changes what every connected AI client can see and call. If it is
intended, replace ``exposed_tools.json`` with the new list, which the failure
message prints.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

pytest.importorskip("mcp")

from src._apps.mcp import bootstrap
from src._apps.mcp.di.container import create_mcp_container

_SNAPSHOT = Path(__file__).with_name("exposed_tools.json")
_REPO_ROOT = Path(__file__).resolve().parents[4]


def _exposed() -> list[dict]:
    registry = bootstrap.register_domain_tools(create_mcp_container())
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "input": tool.parameters,
            "output": tool.output_schema,
        }
        for tool in registry.tools
    ]


def test_the_exposed_tools_match_the_snapshot():
    current = json.dumps(_exposed(), indent=2, sort_keys=True) + "\n"
    assert current == _SNAPSHOT.read_text(), f"exposed tools changed:\n{current}"


def test_only_a_domain_with_an_mcp_package_exposes_tools(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(bootstrap, "discover_domains", lambda: ["user", "auth"])
    assert _exposed() == []


def test_a_broken_domain_bootstrap_stops_the_start(monkeypatch: pytest.MonkeyPatch):
    def fail(name: str) -> ModuleType:
        raise ModuleNotFoundError("No module named 'typo'")

    container = create_mcp_container()
    monkeypatch.setattr(bootstrap.importlib, "import_module", fail)
    with pytest.raises(ModuleNotFoundError, match="typo"):
        bootstrap.register_domain_tools(container)


def test_the_server_version_is_the_project_version():
    project = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == bootstrap.SERVER_VERSION
