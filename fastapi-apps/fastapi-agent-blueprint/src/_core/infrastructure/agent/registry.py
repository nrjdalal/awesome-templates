"""Code-owned registry of the agents this application ships (#455, ADR 067).

Sits next to the prompt registry and answers a different question: not "which
prompts can an operator edit" but "which agents exist, which prompts do they
read and which agents do they call".

Agents register at import time, next to their ``register_prompt`` call. The
registry imports no provider SDK, so it is complete on an install without the
``pydantic-ai`` extra. The model an agent runs on is not part of the spec: it is
a deployment setting, and a copy here would go stale.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class AgentSpec:
    """What an agent is, as declared by the code that implements it.

    ``name`` is the ``agent_name`` the agent writes to the usage ledger, so the
    catalog and the ledger can be joined on it.

    ``graph`` is a loader, not a graph: building one imports ``pydantic-graph``,
    which the ``pydantic-ai`` extra provides. Calling it without that extra
    raises ``ImportError``. The value it returns has ``render() -> str``
    (Mermaid source).
    """

    name: str
    description: str
    prompt_names: tuple[str, ...] = ()
    sub_agents: tuple[str, ...] = ()
    # Not compared: a module re-imported under test creates a new function
    # object for the same loader, which is not a conflicting registration.
    graph: Callable[[], Any] | None = field(default=None, compare=False)


_REGISTRY: dict[str, AgentSpec] = {}


class AgentRegistrationConflict(ValueError):
    """Two call sites registered one agent name with different specs."""


def register_agent(spec: AgentSpec) -> None:
    """Add ``spec`` to the catalog. Idempotent for an equal spec.

    ``prompt_names`` and ``sub_agents`` are not resolved here, because the agent
    they name may be imported later. ``test_agent_registry.py`` checks that every
    reference in the shipped catalog resolves.
    """
    if not spec.name or not spec.description:
        raise ValueError("agent name and description must be non-empty")
    if spec.name in spec.sub_agents:
        raise ValueError(f"agent {spec.name!r} cannot be its own sub-agent")
    existing = _REGISTRY.get(spec.name)
    if existing is not None and existing != spec:
        raise AgentRegistrationConflict(
            f"agent {spec.name!r} is already registered with a different spec"
        )
    _REGISTRY[spec.name] = spec


def registered_agents() -> MappingProxyType[str, AgentSpec]:
    """Read-only view of ``{name: spec}``."""
    return MappingProxyType(_REGISTRY)
