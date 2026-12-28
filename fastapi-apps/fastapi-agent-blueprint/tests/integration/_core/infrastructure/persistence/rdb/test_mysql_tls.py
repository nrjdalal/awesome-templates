"""Encrypted connections to a real MySQL server, which offers TLS by default."""

import ssl

import certifi
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from tests.db_server import ENGINE, login_options

pytestmark = pytest.mark.skipif(ENGINE != "mysql", reason="needs MySQL")

CIPHER = text("SHOW STATUS LIKE 'Ssl_cipher'")


async def _ciphers(mode: str | None = None, ca: str | None = None) -> list[str]:
    """Of the application's connection and of the synchronous one."""
    config = DatabaseConfig.from_env("prod", ENGINE, ssl_mode=mode, ssl_ca=ca)
    database = Database(**login_options(), config=config)
    try:
        async with database.async_engine.connect() as connection:
            application = (await connection.execute(CIPHER)).one()[1]
        with database.engine.connect() as connection:
            synchronous = connection.execute(CIPHER).one()[1]
    finally:
        await database.dispose()
    return [application, synchronous]


async def test_production_encrypts_unless_told_otherwise():
    assert all(await _ciphers())
    assert await _ciphers("disable") == ["", ""]


async def test_a_certificate_from_another_authority_is_refused():
    with pytest.raises(OperationalError) as refused:
        await _ciphers("verify-ca", certifi.where())

    assert refused.value.orig
    assert isinstance(refused.value.orig.__cause__, ssl.SSLCertVerificationError)
