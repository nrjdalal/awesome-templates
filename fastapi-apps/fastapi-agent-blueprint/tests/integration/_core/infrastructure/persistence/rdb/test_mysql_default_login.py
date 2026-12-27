"""MySQL's default login method works with the packages of a plain install.

``caching_sha2_password`` encrypts the password with the server's key when the
server has not cached the account and the connection has no TLS. Both drivers leave
that to ``cryptography``.
"""

import pytest
from sqlalchemy import create_engine, text

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from tests.db_server import ENGINE, login_options, sync_dsn

pytestmark = pytest.mark.skipif(ENGINE != "mysql", reason="MySQL only")

USER, PASSWORD = "default_login_test", "default-login-pw"  # noqa: S105


@pytest.fixture
def uncached_account():
    admin = create_engine(sync_dsn(login_options()), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP USER IF EXISTS {USER}"))
        connection.execute(
            text(
                f"CREATE USER {USER} IDENTIFIED WITH caching_sha2_password"
                f" BY '{PASSWORD}'"
            )
        )
        yield lambda: connection.execute(text("FLUSH PRIVILEGES"))
        connection.execute(text(f"DROP USER {USER}"))
    admin.dispose()


@pytest.mark.asyncio
async def test_both_drivers_log_in(uncached_account):
    options = login_options() | {
        "database_user": USER,
        "database_password": PASSWORD,
    }
    database = Database(**options, config=DatabaseConfig())
    try:
        uncached_account()
        assert await database.check_connection() is True
        uncached_account()
        with database.engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar() == 1
    finally:
        await database.dispose()
