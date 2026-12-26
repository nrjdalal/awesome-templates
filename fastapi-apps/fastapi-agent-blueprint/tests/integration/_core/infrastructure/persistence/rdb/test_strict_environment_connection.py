"""Connect to a real server with the settings of stg and prod.

Runs against PostgreSQL in the CI ``postgresql`` job, and against MySQL with
``TEST_DB_ENGINE=mysql``. SQLite has no connection options.
"""

import os
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy import text

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database

ENGINE = os.environ.get("TEST_DB_ENGINE", "sqlite").lower()

pytestmark = pytest.mark.skipif(ENGINE == "sqlite", reason="needs a database server")


@pytest_asyncio.fixture(params=["stg", "prod"])
async def database(request) -> AsyncGenerator[Database, None]:
    db = Database(
        database_engine=ENGINE,
        database_user=os.environ.get("TEST_DB_USER", "postgres"),
        database_password=os.environ.get("TEST_DB_PASSWORD", "postgres"),
        database_host=os.environ.get("TEST_DB_HOST", "localhost"),
        database_port=int(os.environ.get("TEST_DB_PORT", "5432")),
        database_name=os.environ.get("TEST_DB_NAME", "postgres"),
        config=DatabaseConfig.from_env(request.param, ENGINE),
    )
    yield db
    await db.dispose()


@pytest.mark.asyncio
async def test_the_health_check_passes(database: Database):
    assert await database.check_connection() is True


@pytest.mark.asyncio
@pytest.mark.skipif(ENGINE != "postgresql", reason="PostgreSQL settings")
async def test_the_server_applies_the_session_limits(database: Database):
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT name, setting, source FROM pg_settings WHERE name IN"
                " ('statement_timeout', 'idle_in_transaction_session_timeout',"
                " 'application_name')"
            )
        )

    # Milliseconds. ``client`` is the source of a value this connection asked for.
    assert {tuple(row) for row in rows} == {
        ("statement_timeout", "30000", "client"),
        ("idle_in_transaction_session_timeout", "300000", "client"),
        ("application_name", "server_api", "client"),
    }
