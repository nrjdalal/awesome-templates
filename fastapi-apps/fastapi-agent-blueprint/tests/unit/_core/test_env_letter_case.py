"""``ENV`` means the same whatever its letter case.

``Settings`` already accepted ``ENV=PROD``, but some readers compared the raw
value: such a deployment passed the production boot checks and then ran on the
database and HTTP settings of a local machine.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from src._core.environment import normalize_env
from tests.support.container_env import BASE_ENV, REPO_ROOT, resolve_in_env

_PROBE = """
from src._core.config import settings
http = container.http_client()._config
result = {
    "env": settings.env,
    "is_dev": settings.is_dev,
    "log_json": settings.effective_log_json,
    "docs_url": settings.docs_url,
    "database": container.db_config().model_dump(),
    "http_total_timeout": http["timeout"].total,
    "http_connector": http["connector_kwargs"],
}
"""

# What the stricter environments need to boot at all.
_STRICT_ENV = {
    "DATABASE_ENGINE": "postgresql",
    "DATABASE_HOST": "db.internal",
    "DATABASE_NAME": "app",
    "BROKER_TYPE": "rabbitmq",
    "RABBITMQ_URL": "amqp://app:s3cure-value@mq.internal/",
    "JWT_SECRET_KEY": "customer-realm-secret-value-for-this-test",
    "ADMIN_JWT_SECRET_KEY": "admin-realm-secret-value-for-this-test-x",
    "ALLOW_ORIGINS": '["https://app.example.com"]',
}


@cache
def _resolved(env: str) -> dict[str, Any]:
    return resolve_in_env({**_STRICT_ENV, "ENV": env}, _PROBE)


@pytest.mark.slow
@pytest.mark.parametrize(
    ("written", "meant"),
    [("PROD", "prod"), ("Stg", "stg"), ("DEV", "dev"), ("Local", "local")],
)
def test_app_settings_do_not_depend_on_the_letter_case(written: str, meant: str):
    assert _resolved(written) == _resolved(meant)


@pytest.mark.slow
def test_production_settings_differ_from_local_ones():
    """Without this, the comparison above could pass by comparing nothing."""
    prod, local = _resolved("prod"), _resolved("local")

    for key in ("database", "http_total_timeout", "http_connector", "log_json"):
        assert prod[key] != local[key]


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """The files these tests start, in a folder without ``.env`` and ``_env/``.

    In the real one, a developer's ``_env/prod.env`` would send a test to the
    database it names.
    """
    (tmp_path / "scripts").mkdir()
    # Copied: the script looks for ``_env`` next to the file a link points to.
    shutil.copy(REPO_ROOT / "scripts" / "seed_demo_admin.py", tmp_path / "scripts")
    shutil.copy(REPO_ROOT / "alembic.ini", tmp_path)
    (tmp_path / "migrations").symlink_to(REPO_ROOT / "migrations")
    return tmp_path


def _run(
    checkout: Path, *arguments: str, **env: str
) -> subprocess.CompletedProcess[str]:
    passed = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=checkout,
        env={**passed, "PYTHONPATH": str(REPO_ROOT), **BASE_ENV, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.slow
def test_migrations_accept_any_letter_case(checkout: Path):
    done = _run(checkout, "-m", "alembic", "current", ENV="PROD")

    assert done.returncode == 0, done.stderr[-2000:]
    assert "Alembic ENV: prod (source: environment)" in done.stdout


@pytest.mark.parametrize("name", ["production", "Production", "", " prod"])
def test_an_unknown_name_is_left_as_written(name: str):
    assert normalize_env(name) == name


@pytest.mark.slow
@pytest.mark.parametrize("env", ["prod", "PROD", "Stg"])
def test_no_demo_admin_in_a_strict_environment(checkout: Path, env: str):
    script = "scripts/seed_demo_admin.py"
    by_argument = _run(checkout, script, "--env", env)
    # No such file: ENV comes from the process, as it does in a container.
    by_process = _run(
        checkout,
        script,
        "--env",
        "no-such-file",
        **{**_STRICT_ENV, "DATABASE_ENGINE": "sqlite", "DATABASE_NAME": ":memory:"},
        ENV=env,
    )

    for done in (by_argument, by_process):
        assert done.returncode == 2, done.stderr[-2000:]
        assert "Refusing to seed a demo admin" in done.stderr
