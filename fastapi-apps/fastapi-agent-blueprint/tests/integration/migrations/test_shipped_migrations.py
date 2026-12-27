"""Run the shipped migrations up, down and up again on the engine under test.

SQLite by default; PostgreSQL and MySQL in their legs of the CI ``test`` matrix.
Everything happens in a database of its own. Alembic starts in an empty directory,
because ``migrations/env.py`` prefers ``_env/{ENV}.env`` over the environment: from
the repository it would migrate the developer's own database.
"""

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, inspect, text

from tests.db_server import ENGINE, server_options, sync_dsn

REPO_ROOT = Path(__file__).resolve().parents[3]

RUN = """
import sys
from alembic import command
from alembic.config import Config

config = Config()
config.set_main_option("script_location", sys.argv[1])
getattr(command, sys.argv[2])(config, sys.argv[3])
"""

Migrate = Callable[[str, str], None]


@pytest.fixture
def options(tmp_path) -> Iterator[dict]:
    if ENGINE == "sqlite":
        yield {
            "database_engine": "sqlite",
            "database_user": "",
            "database_password": "",
            "database_host": "",
            "database_port": 0,
            "database_name": str(tmp_path / "migrations.db"),
        }
        return
    server = server_options()
    name = f"{server['database_name']}_migrations"
    admin = create_engine(sync_dsn(server), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name}"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    yield server | {"database_name": name}
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name}"))
    admin.dispose()


@pytest.fixture
def database(options) -> Iterator[Engine]:
    engine = create_engine(sync_dsn(options))
    yield engine
    engine.dispose()


@pytest.fixture
def migrate(options, tmp_path) -> Migrate:
    environment = {
        **os.environ,
        **{name.upper(): str(value) for name, value in options.items()},
        "ENV": "local",
        "PYTHONPATH": str(REPO_ROOT),
    }

    def run(direction: str, revision: str) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                RUN,
                str(REPO_ROOT / "migrations"),
                direction,
                revision,
            ],
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr[-2000:]

    return run


def _names(database: Engine, table: str) -> list[str]:
    quoted = database.dialect.identifier_preparer.quote_identifier(table)
    with database.connect() as connection:
        rows = connection.execute(text(f"SELECT username FROM {quoted} ORDER BY id"))
        return list(rows.scalars())


def test_the_migrations_run_up_down_and_up_again(database: Engine, migrate: Migrate):
    migrate("upgrade", "0005_add_user_role")
    user = database.dialect.identifier_preparer.quote_identifier("user")
    with database.begin() as connection:
        for name, role in (("alice", "user"), ("root", "admin")):
            connection.execute(
                text(
                    f"INSERT INTO {user} (username, full_name, email, password, role)"
                    " VALUES (:name, :name, :name, 'x', :role)"
                ),
                {"name": name, "role": role},
            )

    # 0006 backfills the rows, 0009 moves the admin to its own table.
    migrate("upgrade", "head")
    assert _names(database, "user") == ["alice"]
    assert _names(database, "admin_identity") == ["root"]

    migrate("downgrade", "0008_ai_usage_guardrail_flag")
    assert _names(database, "user") == ["alice", "root"]

    migrate("downgrade", "base")
    assert inspect(database).get_table_names() == ["alembic_version"]

    migrate("upgrade", "head")
    assert _names(database, "admin_identity") == []
