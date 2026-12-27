"""Keep unit tests from changing a server that has already booted (#518).

pytest imports every test module before it runs the first test, and several of
them import the server app. Its dependency wiring is process-wide, so a unit test
that wires or unwires a module would change it for every later e2e test.
"""

from collections.abc import Iterator

import pytest
from dependency_injector import wiring


@pytest.fixture(autouse=True)
def _restore_dependency_wiring() -> Iterator[None]:
    # The library has no public way to read what a function is wired to.
    functions = wiring._patched_registry._callables  # noqa: SLF001
    # A function that is not wired yet is left out: if the server boots inside this
    # test, its wiring has to stay.
    before = {
        patched: (dict(patched.injections), dict(patched.closing))
        for patched in functions.values()
        if patched.injections
    }
    yield
    for patched, (injections, closing) in before.items():
        patched.injections = injections
        patched.closing = closing
