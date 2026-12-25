"""Sibling domain containers in the app container (#455)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from dependency_injector import containers, providers

from src._apps.server.di.container import create_server_container
from src._apps.worker.di.container import create_worker_container
from src._core.infrastructure import discovery
from src._core.infrastructure.di.core_container import CoreContainer
from src._core.infrastructure.discovery import (
    DomainWiringError,
    discover_domains,
    register_domain_containers,
)


class _Store:
    """Stands in for process-local state such as the in-memory vector store."""


def _provider_domain():
    class ProviderContainer(containers.DeclarativeContainer):
        core_container = providers.DependenciesContainer()
        store = providers.Singleton(_Store)

    return ProviderContainer


def _consumer_domain(*declared: str):
    body: dict[str, Any] = {
        "core_container": providers.DependenciesContainer(),
        **{f"{name}_container": providers.DependenciesContainer() for name in declared},
    }
    if declared:
        body["store"] = providers.Factory(
            lambda store: store, store=body[f"{declared[0]}_container"].store
        )
    return type("ConsumerContainer", (containers.DeclarativeContainer,), body)


def _tree(
    monkeypatch: pytest.MonkeyPatch, classes: dict
) -> containers.DynamicContainer:
    monkeypatch.setattr(discovery, "discover_domains", lambda: list(classes))
    monkeypatch.setattr(discovery, "load_domain_container", classes.__getitem__)
    container = containers.DynamicContainer()
    container.core_container = providers.Container(CoreContainer)
    register_domain_containers(container)
    return container


# "a_consumer" sorts before "provider": the order of discovery must not matter.
@pytest.mark.parametrize("consumer", ["a_consumer", "z_consumer"])
def test_declared_sibling_is_the_live_container(monkeypatch, consumer) -> None:
    names = sorted([consumer, "provider"])
    classes = {
        n: _provider_domain() if n == "provider" else _consumer_domain("provider")
        for n in names
    }
    container: Any = _tree(monkeypatch, classes)

    assert (
        getattr(container, f"{consumer}_container").store()
        is container.provider_container.store()
    )


def test_cycle_stops_the_boot_with_the_path(monkeypatch) -> None:
    classes = {"a": _consumer_domain("b"), "b": _consumer_domain("a")}
    with pytest.raises(DomainWiringError, match="a -> b -> a"):
        _tree(monkeypatch, classes)


def test_unknown_domain_stops_the_boot_with_its_name(monkeypatch) -> None:
    with pytest.raises(DomainWiringError, match="'a' declares 'ghost_container'"):
        _tree(monkeypatch, {"a": _consumer_domain("ghost")})


@pytest.mark.parametrize("app", ["server", "worker"])
def test_domains_that_declare_nothing_get_only_the_core_container(
    monkeypatch, app
) -> None:
    """Pins the pre-#455 wiring for every existing domain."""
    received: dict[str, set[str]] = {}
    real = providers.Container

    def spy(cls, *args, **kwargs):
        if kwargs:
            received[cls.__module__.split(".")[1]] = set(kwargs)
        return real(cls, *args, **kwargs)

    # Replaced in this module only: dependency_injector itself uses the real one.
    monkeypatch.setattr(
        discovery,
        "providers",
        SimpleNamespace(
            Container=spy, DependenciesContainer=providers.DependenciesContainer
        ),
    )
    if app == "server":
        container = create_server_container()
    else:
        container = create_worker_container(CoreContainer())

    expected = {name: {"core_container"} for name in discover_domains()}
    expected["research_assistant"] = {"core_container", "docs_container"}
    assert received == expected
    assert all(hasattr(container, f"{name}_container") for name in discover_domains())


def test_research_assistant_searches_the_store_docs_writes_to() -> None:
    container: Any = create_server_container()
    docs = container.docs_container()
    research = container.research_assistant_container()

    assert research.docs_container.chunk_vector_store() is docs.chunk_vector_store()
    assert research.docs_container.embedder() is docs.embedder()
