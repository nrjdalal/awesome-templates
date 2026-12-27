"""Unit tests may run before e2e tests in one process (#518).

``pytest tests/`` runs e2e first, so CI never sees the other order. Each unit
module below once changed the booted server, or kept the process from exiting.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("nicegui")

_ROOT = Path(__file__).resolve().parents[2]
_UNIT_THEN_E2E = (
    "tests/unit/_core/infrastructure/admin/audit/test_audit_phase2.py",
    "tests/unit/_core/infrastructure/admin/audit/test_audit_auth_instrumentation.py",
    "tests/unit/_core/infrastructure/admin/test_auth.py",
    "tests/unit/_apps/worker/test_task_bootstrap_order.py",
    "tests/unit/streaming_chat",
    "tests/unit/tools/test_aws_lambda_deploy.py",
    # What each of them broke, or read.
    "tests/e2e/_core/test_inline_task_runtime.py",
    "tests/e2e/auth/test_auth_router.py::test_register_login_me_refresh_and_logout",
    "tests/e2e/docs/test_docs_router.py"
    "::test_create_large_document_defers_ingestion_to_worker",
    "tests/e2e/research_assistant/test_admin_sample_run.py",
    "tests/e2e/test_admin_behind_proxy.py::test_the_api_keeps_its_addresses",
)


# Run after a unit test that boots the server inside the test. No e2e module can take
# this place: they import the server, which boots it before any test runs.
_SERVER_IS_STILL_WIRED = """
def test_a_bad_token_is_refused():
    from starlette.testclient import TestClient

    from src._apps.server.app import app

    client = TestClient(
        app, base_url="http://127.0.0.1", raise_server_exceptions=False
    )
    response = client.get("/v1/auth/me", headers={"Authorization": "Bearer bad"})
    assert response.status_code == 401, response.text
"""


def _run_pytest(tests: list[str], database: Path) -> None:
    """Run ``tests`` in this order in a process of their own; all have to pass."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("DATABASE_", "TEST_DB_"))
    }
    env |= {
        "ENV": "local",
        "ADMIN_BOOTSTRAP_ENABLED": "false",
        "ADMIN_STORAGE_SECRET": "suite-order-test",
        "DATABASE_ENGINE": "sqlite",
        "DATABASE_NAME": str(database),
        "TEST_DB_ENGINE": "sqlite",
    }

    # A process that does not exit ends in TimeoutExpired.
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        + ["-c", str(_ROOT / "pyproject.toml"), *tests],
        cwd=_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-2000:]


def test_unit_tests_before_e2e_pass_exit_and_leave_the_database_alone(tmp_path):
    configured_database = tmp_path / "developer.db"

    _run_pytest(list(_UNIT_THEN_E2E), configured_database)

    # SQLite creates the file on the first connection.
    assert not configured_database.exists()


def test_a_server_booted_inside_a_unit_test_stays_wired(tmp_path):
    later_test = tmp_path / "test_later.py"
    later_test.write_text(_SERVER_IS_STILL_WIRED)

    _run_pytest(
        ["tests/unit/_apps/admin/test_admin_container_topology.py", str(later_test)],
        tmp_path / "developer.db",
    )
