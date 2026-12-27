"""Run these tests without the audit log of a booted server (#518).

With it, a login in a test is written to the database ``DATABASE_*`` points at,
which is the developer's own, and the open SQLite connection keeps pytest from
exiting. ``monkeypatch`` also puts back what a test here replaces.
"""

import sys

import pytest

_AUDIT_LOGGER = "src._core.infrastructure.admin.audit.logger"


@pytest.fixture(autouse=True)
def _no_audit_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    # Not imported here: the module needs the ``admin`` extra.
    if module := sys.modules.get(_AUDIT_LOGGER):
        monkeypatch.setattr(module, "_audit_logger", None)
        monkeypatch.setattr(module, "_audit_repository", None)
