"""Agent catalog (#455, ADR 067)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src._core.infrastructure.agent import registry
from src._core.infrastructure.agent.registry import AgentSpec
from src._core.infrastructure.discovery import discover_domains, load_domain_container
from src._core.infrastructure.prompt.registry import registered_prompts

_REPO_ROOT = Path(__file__).resolve().parents[5]


@pytest.fixture
def empty_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_REGISTRY", {})


@pytest.fixture
def shipped_agents():
    # The same imports a server or worker boot performs.
    for domain in discover_domains():
        load_domain_container(domain)
    return registry.registered_agents()


def test_registration_is_idempotent_and_rejects_a_second_spec(empty_registry) -> None:
    spec = AgentSpec(name="a", description="does a", graph=lambda: None)
    registry.register_agent(spec)
    # A re-imported module registers an equal spec with a new loader function.
    registry.register_agent(
        AgentSpec(name="a", description="does a", graph=lambda: None)
    )
    with pytest.raises(registry.AgentRegistrationConflict):
        registry.register_agent(AgentSpec(name="a", description="does b"))
    assert registry.registered_agents()["a"].description == "does a"


@pytest.mark.parametrize(
    "spec",
    [
        AgentSpec(name="", description="x"),
        AgentSpec(name="a", description=""),
        AgentSpec(name="a", description="x", sub_agents=("a",)),
    ],
)
def test_invalid_specs_are_rejected(empty_registry, spec: AgentSpec) -> None:
    with pytest.raises(ValueError):
        registry.register_agent(spec)


def test_every_shipped_agent_is_registered(shipped_agents) -> None:
    assert set(shipped_agents) == {
        "classification",
        "docs_answer",
        "research_assistant",
        "research_summary",
    }


def test_every_reference_in_the_catalog_resolves(shipped_agents) -> None:
    prompts = registered_prompts()
    for spec in shipped_agents.values():
        assert spec.prompt_names, f"{spec.name} registers no prompt"
        assert set(spec.prompt_names) <= set(prompts), spec.name
        assert set(spec.sub_agents) <= set(shipped_agents), spec.name


def test_every_agent_reads_its_own_prompt(shipped_agents) -> None:
    owned = [name for spec in shipped_agents.values() for name in spec.prompt_names]
    assert len(owned) == len(set(owned))


def test_every_registered_prompt_belongs_to_an_agent(shipped_agents) -> None:
    owned = {name for spec in shipped_agents.values() for name in spec.prompt_names}
    assert owned == {
        "classification",
        "docs_answer",
        "research_assistant",
        "research_summary",
    }


def test_catalog_is_complete_without_pydantic_ai() -> None:
    """#456 renders the catalog on an install without the ``pydantic-ai`` extra."""
    script = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in ('pydantic_ai', 'pydantic_graph'):\n"
        "            raise ModuleNotFoundError(name, name=name)\n"
        "sys.meta_path.insert(0, Block())\n"
        "from src._core.infrastructure.discovery import discover_domains, "
        "load_domain_container\n"
        "for d in discover_domains(): load_domain_container(d)\n"
        "from src._core.infrastructure.agent.registry import registered_agents\n"
        "agents = registered_agents()\n"
        "print(sorted(agents))\n"
        "try: agents['research_assistant'].graph()\n"
        "except ImportError: print('graph needs the extra')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=_REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert (
        "['classification', 'docs_answer', 'research_assistant', 'research_summary']"
        in result.stdout
    )
    assert "graph needs the extra" in result.stdout
