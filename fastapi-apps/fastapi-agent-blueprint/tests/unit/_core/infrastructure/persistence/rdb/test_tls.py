"""What the drivers send to a server without TLS, and to one with it.

The servers here speak just enough of each protocol to see how a client begins.
"""

import asyncio
import contextlib
import datetime
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Database
from src._core.infrastructure.persistence.rdb.tls import create_engine_from_environ
from tests.support.container_env import REPO_ROOT

USER = "someone"
ENGINES = pytest.mark.parametrize("engine", ["postgresql", "mysql"])
CLIENTS = pytest.mark.parametrize(
    "client", ["application", "synchronous", "migrations"]
)

# How a PostgreSQL client begins if it wants TLS. MySQL servers speak first.
ASK_FOR_TLS = struct.pack("!II", 8, 80877103)
# CLIENT_PROTOCOL_41, SECURE_CONNECTION and PLUGIN_AUTH. CLIENT_SSL is 0x800.
_MYSQL_CAPABILITIES = 0x00088200


def _mysql_greeting(tls: bool) -> bytes:
    capabilities = _MYSQL_CAPABILITIES | (0x800 if tls else 0)
    body = (
        b"\x0a8.4.0\0"
        + struct.pack("<I", 1)
        + b"12345678\0"
        + struct.pack("<H", capabilities & 0xFFFF)
        + struct.pack("<BHHB", 45, 2, capabilities >> 16, 21)
        + bytes(10)
        + b"123456789012\0"
        + b"caching_sha2_password\0"
    )
    return struct.pack("<I", len(body)) + body


class Server:
    """Records what a client sends before and after the switch to TLS."""

    def __init__(self, engine: str, certificate: Path | None) -> None:
        self.clear = b""
        self.encrypted = b""
        self._engine = engine
        self._context = None
        if certificate:
            self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._context.load_cert_chain(certificate)
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self._socket.accept()
            except OSError:
                return
            with client:
                client.settimeout(5)
                # The client may go away, or refuse the certificate.
                with contextlib.suppress(OSError):
                    self._answer(client)

    def _answer(self, client: socket.socket) -> None:
        if self._engine == "mysql":
            client.sendall(_mysql_greeting(tls=self._context is not None))
            self.clear += client.recv(36)
        else:
            start = client.recv(8)
            self.clear += start
            if start == ASK_FOR_TLS:
                client.sendall(b"S" if self._context else b"N")
        if not self._context:
            self.clear += client.recv(4096)
            return
        with self._context.wrap_socket(client, server_side=True) as encrypted:
            self.encrypted += encrypted.recv(4096)

    def stop(self) -> None:
        self._socket.close()


@pytest.fixture
def serve() -> Iterator[Callable[..., Server]]:
    servers: list[Server] = []

    def start(engine: str, certificate: Path | None = None) -> Server:
        servers.append(Server(engine, certificate))
        return servers[-1]

    yield start
    for server in servers:
        server.stop()


def _certificate(folder: Path, host: str) -> Path:
    """Signed by itself, so that it is its own authority."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    file = folder / f"{host}.pem"
    file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    return file


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _certificate(tmp_path_factory.mktemp("tls"), "localhost")


@pytest.fixture(scope="module")
def other_certificate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _certificate(tmp_path_factory.mktemp("tls"), "db.example")


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PGSSLMODE", "PGSSLROOTCERT", "DATABASE_SSL_MODE", "DATABASE_SSL_CA"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def connect(monkeypatch: pytest.MonkeyPatch) -> Callable[..., str]:
    """Try to log in, return the error. No server here lets anyone in."""

    def database(
        engine: str, port: int, name: str, env: str, mode: str | None, ca: str | None
    ) -> Database:
        return Database(
            database_engine=engine,
            database_user=USER,
            database_password="secret",  # noqa: S106
            database_host="localhost",
            database_port=port,
            database_name=name,
            config=DatabaseConfig.from_env(env, engine, ssl_mode=mode, ssl_ca=ca),
        )

    def application(*arguments: Any) -> None:
        async def login() -> None:
            async with database(*arguments).async_engine.connect():
                pass

        asyncio.run(login())

    def synchronous(*arguments: Any) -> None:
        with database(*arguments).engine.connect():
            pass

    def migrations(
        engine: str, port: int, name: str, env: str, mode: str | None, ca: str | None
    ) -> None:
        if mode:
            monkeypatch.setenv("DATABASE_SSL_MODE", mode)
        if ca:
            monkeypatch.setenv("DATABASE_SSL_CA", ca)
        driver = {"postgresql": "psycopg", "mysql": "pymysql"}[engine]
        url = f"{engine}+{driver}://{USER}:secret@localhost:{port}/{name}"
        with create_engine_from_environ(url, env).connect():
            pass

    def run(
        client: str,
        server: Server,
        engine: str,
        env: str = "prod",
        mode: str | None = None,
        ca: Path | None = None,
        name: str = "app",
    ) -> str:
        login = {
            "application": application,
            "synchronous": synchronous,
            "migrations": migrations,
        }[client]
        with pytest.raises(Exception) as error:  # noqa: PT011
            login(engine, server.port, name, env, mode, str(ca) if ca else None)
        return str(error.value)

    return run


@ENGINES
@CLIENTS
@pytest.mark.parametrize("mode", [None, "require", "verify-full"])
def test_no_login_is_sent_to_a_server_without_tls(
    connect, serve, certificate, engine: str, client: str, mode: str | None
):
    server = serve(engine)
    ca = certificate if mode == "verify-full" else None

    connect(client, server, engine, mode=mode, ca=ca)

    assert server.clear == (ASK_FOR_TLS if engine == "postgresql" else b"")


@CLIENTS
def test_the_refusal_names_the_safe_way_first(connect, serve, client: str):
    error = connect(client, serve("mysql"), "mysql")

    assert "does not offer TLS. Turn it on there" in error
    assert error.index("trusted network") < error.index("DATABASE_SSL_MODE=disable")


@pytest.mark.parametrize("client", ["synchronous", "migrations"])
@pytest.mark.parametrize(
    ("engine", "option"),
    [
        ("mysql", "ssl_disabled=true"),
        ("mysql", "ssl_verify_cert=0"),
        ("mysql", "ssl_ca=/no/such/file"),
        ("postgresql", "sslmode=disable"),
    ],
)
def test_options_in_the_url_do_not_weaken_the_mode(
    connect, serve, certificate, other_certificate, engine, client: str, option: str
):
    server = serve(engine, other_certificate)

    connect(
        client,
        server,
        engine,
        mode="verify-full",
        ca=certificate,
        name=f"app?{option}",
    )

    assert USER.encode() not in server.clear + server.encrypted


@ENGINES
@CLIENTS
@pytest.mark.parametrize(("env", "mode"), [("prod", "disable"), ("local", None)])
def test_a_server_without_tls_still_works_where_allowed(
    connect, serve, engine: str, client: str, env: str, mode: str | None
):
    server = serve(engine)

    connect(client, server, engine, env=env, mode=mode)

    assert USER.encode() in server.clear


@ENGINES
@CLIENTS
def test_production_logs_in_over_tls(
    connect, serve, certificate, engine: str, client: str
):
    server = serve(engine, certificate)

    connect(client, server, engine)

    assert USER.encode() in server.encrypted
    assert USER.encode() not in server.clear


@ENGINES
@CLIENTS
def test_the_certificate_is_checked_when_asked(
    connect, serve, certificate, other_certificate, engine: str, client: str
):
    """``verify-ca`` checks who signed it, ``verify-full`` also the host name."""
    cases = [
        ("verify-ca", certificate, certificate, True),
        ("verify-full", certificate, certificate, True),
        ("verify-ca", certificate, other_certificate, False),
        ("verify-full", certificate, other_certificate, False),
        ("verify-ca", other_certificate, other_certificate, True),
        ("verify-full", other_certificate, other_certificate, False),
    ]
    for mode, presented, ca, accepted in cases:
        server = serve(engine, presented)
        connect(client, server, engine, mode=mode, ca=ca)
        assert (USER.encode() in server.encrypted) is accepted, (mode, presented, ca)


@CLIENTS
def test_postgresql_checks_the_certificate_as_its_own_variables_say(
    connect, serve, other_certificate, client: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("PGSSLMODE", "verify-full")
    monkeypatch.setenv("PGSSLROOTCERT", str(other_certificate))
    server = serve("postgresql", other_certificate)

    connect(client, server, "postgresql")

    assert server.encrypted == b""


@CLIENTS
def test_postgresql_checks_the_certificate_if_a_root_is_given(
    connect, serve, certificate, other_certificate, client: str, monkeypatch
):
    monkeypatch.setenv("PGSSLROOTCERT", str(certificate))
    known = serve("postgresql", certificate)
    unknown = serve("postgresql", other_certificate)

    connect(client, known, "postgresql", mode="require")
    connect(client, unknown, "postgresql", mode="require")

    assert USER.encode() in known.encrypted
    assert unknown.encrypted == b""


@pytest.mark.slow
@ENGINES
@pytest.mark.parametrize(
    "command",
    [
        ["-m", "alembic", "upgrade", "head"],
        ["tools/migrate_legacy_revision_ids.py", "--env", "prod"],
    ],
    ids=["alembic", "legacy-ids"],
)
def test_the_commands_use_the_same_settings(
    serve, tmp_path: Path, engine: str, command: list[str]
):
    # Copies: next to the real files, a developer's ``_env/prod.env`` would win.
    (tmp_path / "tools").mkdir()
    shutil.copy(REPO_ROOT / "tools/migrate_legacy_revision_ids.py", tmp_path / "tools")
    shutil.copy(REPO_ROOT / "alembic.ini", tmp_path)
    (tmp_path / "migrations").symlink_to(REPO_ROOT / "migrations")
    passed = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}

    def sent(**settings: str) -> bytes:
        server = serve(engine)
        done = subprocess.run(
            [sys.executable, *command],
            cwd=tmp_path,
            env=passed
            | {
                "PYTHONPATH": str(REPO_ROOT),
                "ENV": "prod",
                "DATABASE_ENGINE": engine,
                "DATABASE_USER": USER,
                "DATABASE_PASSWORD": "secret",
                "DATABASE_HOST": "localhost",
                "DATABASE_PORT": str(server.port),
                "DATABASE_NAME": "app",
            }
            | settings,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode != 0
        return server.clear

    assert USER.encode() not in sent()
    assert USER.encode() in sent(DATABASE_SSL_MODE="disable")
