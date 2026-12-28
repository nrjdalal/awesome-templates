"""Encrypted connections with the four drivers, see ``src._core.database_ssl``.

The MySQL drivers go on without encryption when the server does not offer it. The
connection classes below end the connection there, before the login.
"""

import os
import ssl
from typing import Any

import aiomysql
from pymysql.connections import Connection as PyMySQLConnection
from pymysql.constants import CLIENT, CR
from pymysql.err import OperationalError
from sqlalchemy import Engine, create_engine, event, make_url

from src._core.database_ssl import resolve_ssl_mode


def _require_tls(server_capabilities: int) -> None:
    if not server_capabilities & CLIENT.SSL:
        raise OperationalError(
            CR.CR_SSL_CONNECTION_ERROR,
            "The server does not offer TLS. Turn it on there, or check what stands "
            "between it and this process. Only on a trusted network: "
            "DATABASE_SSL_MODE=disable. See docs/operations/database-connections.md",
        )


class TlsMySQLConnection(aiomysql.Connection):
    """For the application. Without the ``ssl`` option it changes nothing."""

    async def _get_server_information(self) -> None:
        await super()._get_server_information()
        if self._ssl_context:
            _require_tls(self.server_capabilities)


class _TlsPyMySQLConnection(PyMySQLConnection):
    """For the migrations."""

    def __init__(self, *arguments: Any, ssl: ssl.SSLContext, **options: Any) -> None:
        self._required_context = ssl
        super().__init__(*arguments, ssl=ssl, **options)

    def _get_server_information(self) -> None:
        # The names of the parent are not in the type stubs.
        super()._get_server_information()  # type: ignore[misc]
        _require_tls(self.server_capabilities)  # type: ignore[attr-defined]
        # Options like ``ssl_disabled`` in the URL win over ``ssl``.
        if getattr(self, "ctx", None) is not self._required_context:
            raise OperationalError(
                CR.CR_SSL_CONNECTION_ERROR,
                "The database URL has TLS options of its own, for example in "
                "DATABASE_NAME. Remove them: DATABASE_SSL_MODE decides",
            )


async def _connect_aiomysql(**options: Any) -> aiomysql.Connection:
    connection = TlsMySQLConnection(**options)
    # What ``aiomysql.connect`` does, which offers no way to name the class.
    await connection._connect()
    return connection


def _connect_pymysql(
    _dialect: Any, _record: Any, arguments: Any, options: Any
) -> PyMySQLConnection:
    return _TlsPyMySQLConnection(*arguments, **options)


def _context(mode: str, ca: str | None) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = mode == "verify-full"
    if mode == "require":
        context.verify_mode = ssl.CERT_NONE
    else:
        context.load_verify_locations(ca)
    return context


def async_ssl_args(engine: str, mode: str | None, ca: str | None) -> dict[str, Any]:
    """The ``connect_args`` for asyncpg or aiomysql."""
    if mode is None:
        return {}
    if engine == "postgresql":
        # By name where possible: asyncpg then also reads ``PGSSLCERT`` and the like.
        return {"ssl": _context(mode, ca) if ca else mode}
    if mode == "disable":
        return {}
    return {"ssl": _context(mode, ca), "async_creator_fn": _connect_aiomysql}


def _sync_ssl_args(engine: str, mode: str | None, ca: str | None) -> dict[str, Any]:
    if mode is None:
        return {}
    if engine == "postgresql":
        return {"sslmode": mode, **({"sslrootcert": ca} if ca else {})}
    if mode == "disable":
        return {"ssl_disabled": True}
    return {"ssl": _context(mode, ca)}


def create_sync_engine(
    url: str, mode: str | None, ca: str | None, **options: Any
) -> Engine:
    """``create_engine`` for psycopg, pymysql or SQLite."""
    name = make_url(url).get_backend_name()
    engine = create_engine(url, connect_args=_sync_ssl_args(name, mode, ca), **options)
    if name == "mysql" and mode not in (None, "disable"):
        event.listen(engine, "do_connect", _connect_pymysql)
    return engine


def create_engine_from_environ(url: str, env: str) -> Engine:
    """For what runs without the settings: the migrations and their tools."""
    ca = os.getenv("DATABASE_SSL_CA") or None
    mode = resolve_ssl_mode(
        make_url(url).get_backend_name(), env, os.getenv("DATABASE_SSL_MODE"), ca
    )
    return create_sync_engine(url, mode, ca)
